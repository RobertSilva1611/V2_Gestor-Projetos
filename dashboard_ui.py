from collections import Counter, defaultdict
from datetime import date, datetime
from nicegui import app, ui

from database.connection import get_connection

ETAPA_ORDEM = ["PROJETO", "DESENVOLVIMENTO", "FINALIZACAO", "CONCLUIDA"]
ETAPA_LABELS = {
    "PROJETO": "A Fazer / Backlog",
    "DESENVOLVIMENTO": "Desenvolvimento",
    "FINALIZACAO": "Validação",
    "CONCLUIDA": "Concluída",
}
ETAPA_COLORS = {
    "PROJETO": "#00B8B8",
    "DESENVOLVIMENTO": "#7C3AED",
    "FINALIZACAO": "#F59E0B",
    "CONCLUIDA": "#10B981",
}

PRIORIDADE_ORDEM = ["Crítica", "Alta", "Média", "Baixa"]
PRIORIDADE_COLORS = {
    "Crítica": "#EF4444",
    "Alta": "#F97316",
    "Média": "#3B82F6",
    "Baixa": "#94A3B8",
}

PREFIXO_TIPO = {
    "BI": "BI / Dashboard",
    "AUT": "Automação",
    "EXC": "Excel / Office",
    "DB": "Banco de Dados",
    "OUT": "Outros",
}

TIPO_COLORS = {
    "BI / Dashboard": "#0EA5E9",
    "Automação": "#8B5CF6",
    "Excel / Office": "#10B981",
    "Banco de Dados": "#F59E0B",
    "Outros": "#64748B",
}


def _inferir_tipo_projeto(codigo: str, categoria: str | None) -> str:
    cod = (codigo or "").upper()
    prefix = cod.split("-", 1)[0].strip() if "-" in cod else ""
    if prefix in PREFIXO_TIPO:
        return PREFIXO_TIPO[prefix]
    cat = (categoria or "").lower()
    if "bi" in cat or "dashboard" in cat:
        return "BI / Dashboard"
    if "automa" in cat or "python" in cat:
        return "Automação"
    if "excel" in cat or "office" in cat:
        return "Excel / Office"
    if "banco" in cat or "sql" in cat:
        return "Banco de Dados"
    return "Outros"


def _parse_nomes(texto: str | None) -> list[str]:
    if not texto:
        return []
    return [n.strip() for n in str(texto).split(",") if n and n.strip()]


def _parse_date(valor: str | None) -> date | None:
    if not valor:
        return None
    s = str(valor).strip()[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _carregar_dados_dashboard() -> dict:
    """Faz uma única abertura de conexão para montar todas as métricas do Dashboard."""
    with get_connection() as conn:
        projetos = [
            dict(r)
            for r in conn.execute(
                """
                SELECT
                    p.id,
                    p.codigo,
                    p.nome,
                    p.data_abertura,
                    p.prioridade,
                    pd.impacto,
                    pd.desenvolvedor_responsavel,
                    pd.categoria,
                    pd.prazo_previsto
                FROM projetos p
                LEFT JOIN projeto_detalhes pd ON pd.projeto_id = p.id
                ORDER BY p.id DESC
                """
            ).fetchall()
        ]
        tarefas = [
            dict(r)
            for r in conn.execute(
                """
                SELECT
                    t.id,
                    t.codigo,
                    t.projeto_id,
                    t.titulo,
                    t.prioridade,
                    t.etapa_atual,
                    t.prazo_previsto,
                    t.data_cadastro,
                    td.desenvolvedores
                FROM tarefas t
                LEFT JOIN tarefa_detalhes td ON td.tarefa_id = t.id
                """
            ).fetchall()
        ]

    # Agrupa tarefas por projeto para derivar o status geral de cada projeto
    tarefas_por_proj: dict[int, list[dict]] = defaultdict(list)
    for t in tarefas:
        tarefas_por_proj[int(t["projeto_id"])].append(t)

    proj_por_status = Counter({k: 0 for k in ETAPA_ORDEM})
    proj_por_tipo = Counter()
    proj_por_dev = Counter()
    proj_por_impacto = Counter()
    aberturas_por_mes = Counter()
    proj_map = {}

    for p in projetos:
        pid = int(p["id"])
        proj_map[pid] = p
        ts = tarefas_por_proj.get(pid, [])
        etapas = {str(t.get("etapa_atual") or "PROJETO").upper() for t in ts}

        if not ts:
            status_proj = "PROJETO"
        elif etapas == {"CONCLUIDA"}:
            status_proj = "CONCLUIDA"
        elif "FINALIZACAO" in etapas:
            status_proj = "FINALIZACAO"
        elif "DESENVOLVIMENTO" in etapas:
            status_proj = "DESENVOLVIMENTO"
        else:
            status_proj = "PROJETO"

        proj_por_status[status_proj] += 1

        tipo = _inferir_tipo_projeto(p.get("codigo", ""), p.get("categoria"))
        proj_por_tipo[tipo] += 1

        devs = _parse_nomes(p.get("desenvolvedor_responsavel"))
        if devs:
            for d in devs:
                proj_por_dev[d] += 1
        else:
            proj_por_dev["Sem responsável"] += 1

        impacto = (p.get("impacto") or "Não informado").strip()
        proj_por_impacto[impacto] += 1

        dt_ab = _parse_date(p.get("data_abertura"))
        if dt_ab:
            aberturas_por_mes[dt_ab.strftime("%Y-%m")] += 1

    # Métricas de tarefas
    tarefas_por_status = Counter({k: 0 for k in ETAPA_ORDEM})
    tarefas_por_prioridade = Counter({k: 0 for k in PRIORIDADE_ORDEM})
    carga_dev_status: dict[str, Counter] = defaultdict(Counter)
    atrasadas = []
    vencendo_7d = []
    hoje = date.today()

    for t in tarefas:
        etapa = str(t.get("etapa_atual") or "PROJETO").upper()
        if etapa not in ETAPA_ORDEM:
            etapa = "PROJETO"
        tarefas_por_status[etapa] += 1

        prio = str(t.get("prioridade") or "Média")
        # Normaliza pequenas diferenças de caixa/acento
        prio_norm = prio.strip().capitalize()
        if prio_norm in ("Critica", "Crítica"):
            prio_norm = "Crítica"
        elif prio_norm in ("Media", "Média"):
            prio_norm = "Média"
        tarefas_por_prioridade[prio_norm] += 1

        devs_t = _parse_nomes(t.get("desenvolvedores"))
        if devs_t:
            for d in devs_t:
                carga_dev_status[d][etapa] += 1
        else:
            carga_dev_status["Sem responsável"][etapa] += 1

        prazo = _parse_date(t.get("prazo_previsto"))
        if prazo and etapa != "CONCLUIDA":
            dias = (prazo - hoje).days
            proj = proj_map.get(int(t["projeto_id"]), {})
            item = {
                "projeto_id": int(t["projeto_id"]),
                "projeto_codigo": proj.get("codigo", f"#{t['projeto_id']}"),
                "projeto_nome": proj.get("nome", "Sem nome"),
                "codigo": t.get("codigo", ""),
                "titulo": t.get("titulo", ""),
                "prazo": prazo.strftime("%d/%m/%Y"),
                "dias": dias,
                "prioridade": prio_norm,
            }
            if dias < 0:
                atrasadas.append(item)
            elif dias <= 7:
                vencendo_7d.append(item)

    atrasadas.sort(key=lambda x: x["dias"])
    vencendo_7d.sort(key=lambda x: x["dias"])

    total_tarefas = len(tarefas)
    concluidas = tarefas_por_status["CONCLUIDA"]
    taxa_conclusao = round((concluidas / total_tarefas) * 100, 1) if total_tarefas else 0.0

    return {
        "total_projetos": len(projetos),
        "total_tarefas": total_tarefas,
        "taxa_conclusao": taxa_conclusao,
        "qtd_atrasadas": len(atrasadas),
        "proj_por_status": proj_por_status,
        "tarefas_por_status": tarefas_por_status,
        "proj_por_tipo": proj_por_tipo,
        "proj_por_dev": proj_por_dev,
        "proj_por_impacto": proj_por_impacto,
        "tarefas_por_prioridade": tarefas_por_prioridade,
        "carga_dev_status": carga_dev_status,
        "aberturas_por_mes": aberturas_por_mes,
        "atencao_prazos": (atrasadas + vencendo_7d)[:8],
    }


def _kpi_card(titulo: str, valor: str | int, cor: str, subtitulo: str = "") -> None:
    with ui.card().classes(
        "w-full p-4 rounded-xl bg-white shadow-sm border border-slate-200"
    ).style(f"border-top: 3px solid {cor};"):
        ui.label(titulo).classes("text-[10px] font-bold uppercase tracking-wider text-slate-500")
        ui.label(str(valor)).classes("text-3xl font-extrabold text-slate-900 mt-1 leading-none")
        if subtitulo:
            ui.label(subtitulo).classes("text-[11px] text-slate-400 mt-1.5")


def _chart_card(titulo: str, subtitulo: str = "", classes: str = ""):
    card = ui.card().classes(
        f"w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200 {classes}"
    )
    with card:
        with ui.column().classes("gap-0 mb-2"):
            ui.label(titulo).classes("text-sm font-bold text-slate-800")
            if subtitulo:
                ui.label(subtitulo).classes("text-[11px] text-slate-400")
    return card


def register_dashboard_routes(build_header_fn) -> None:
    """Registra / e /dashboard no app NiceGUI."""

    @ui.page("/")
    @ui.page("/dashboard")
    def dashboard_page() -> None:
        user = app.storage.user.get("user")
        if not user:
            ui.navigate.to("/login")
            return
        build_header_fn(user)
        dados = _carregar_dados_dashboard()

        with ui.column().classes("p-6 w-full max-w-7xl mx-auto gap-5"):
            # Cabeçalho
            with ui.row().classes("w-full items-center justify-between flex-wrap gap-3"):
                with ui.column().classes("gap-0"):
                    ui.label("Dashboard").classes("text-2xl font-bold text-slate-800")
                    ui.label(
                        f"Visão consolidada • {dados['total_projetos']} projeto(s) e {dados['total_tarefas']} tarefa(s)"
                    ).classes("text-xs text-slate-500")
                with ui.row().classes("gap-2"):
                    ui.button(
                        "Atualizar",
                        icon="refresh",
                        on_click=lambda: ui.navigate.to("/dashboard"),
                    ).props("outline dense")
                    ui.button(
                        "Kanban",
                        icon="view_kanban",
                        on_click=lambda: ui.navigate.to("/kanban"),
                    ).props("unelevated dense").classes("bg-slate-900 text-white")

            # Linha 1 — KPIs de Projetos por Status (mantém o visual atual)
            with ui.element("div").classes("w-full grid grid-cols-2 lg:grid-cols-4 gap-4"):
                for etapa in ETAPA_ORDEM:
                    _kpi_card(
                        f"Projetos — {ETAPA_LABELS[etapa]}",
                        dados["proj_por_status"][etapa],
                        ETAPA_COLORS[etapa],
                    )

            # Linha 2 — KPIs Executivos Extras
            with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-3 gap-4"):
                _kpi_card(
                    "Total de Tarefas",
                    dados["total_tarefas"],
                    "#334155",
                    "Somatório de todos os projetos",
                )
                _kpi_card(
                    "Taxa de Conclusão",
                    f"{dados['taxa_conclusao']}%",
                    "#10B981",
                    f"{dados['tarefas_por_status']['CONCLUIDA']} tarefa(s) concluída(s)",
                )
                _kpi_card(
                    "Tarefas Atrasadas",
                    dados["qtd_atrasadas"],
                    "#EF4444" if dados["qtd_atrasadas"] > 0 else "#10B981",
                    "Com prazo vencido e não concluídas",
                )

            # Linha 3 — Status de Projetos + Pizza por Tipo
            with ui.element("div").classes("w-full grid grid-cols-1 lg:grid-cols-12 gap-4"):
                with _chart_card(
                    "Projetos por Status",
                    "Distribuição atual conforme o andamento das tarefas",
                    classes="lg:col-span-7",
                ):
                    ui.echart(
                        {
                            "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
                            "grid": {"left": 36, "right": 16, "top": 24, "bottom": 36},
                            "xAxis": {
                                "type": "category",
                                "data": [ETAPA_LABELS[e] for e in ETAPA_ORDEM],
                                "axisLabel": {"color": "#475569", "fontSize": 11},
                            },
                            "yAxis": {"type": "value", "minInterval": 1},
                            "series": [
                                {
                                    "name": "Projetos",
                                    "type": "bar",
                                    "barMaxWidth": 52,
                                    "label": {"show": True, "position": "top", "fontWeight": "bold"},
                                    "data": [
                                        {
                                            "value": dados["proj_por_status"][e],
                                            "itemStyle": {"color": ETAPA_COLORS[e], "borderRadius": [6, 6, 0, 0]},
                                        }
                                        for e in ETAPA_ORDEM
                                    ],
                                }
                            ],
                        }
                    ).classes("w-full h-72")

                with _chart_card(
                    "Projetos por Tipo",
                    "BI, Automação, Excel, Banco de Dados e Outros",
                    classes="lg:col-span-5",
                ):
                    pizza_data = [
                        {
                            "name": tipo,
                            "value": qtd,
                            "itemStyle": {"color": TIPO_COLORS.get(tipo, "#64748B")},
                        }
                        for tipo, qtd in dados["proj_por_tipo"].most_common()
                    ]
                    ui.echart(
                        {
                            "tooltip": {"trigger": "item", "formatter": "{b}: {c} ({d}%)"},
                            "legend": {"bottom": 0, "textStyle": {"fontSize": 11}},
                            "series": [
                                {
                                    "name": "Tipo",
                                    "type": "pie",
                                    "radius": ["42%", "70%"],
                                    "center": ["50%", "44%"],
                                    "itemStyle": {"borderRadius": 6, "borderColor": "#fff", "borderWidth": 2},
                                    "label": {"show": True, "formatter": "{c} ({d}%)"},
                                    "data": pizza_data or [{"name": "Sem dados", "value": 0}],
                                }
                            ],
                        }
                    ).classes("w-full h-72")

            # Linha 4 — Tarefas por Status + Projetos por Desenvolvedor
            with ui.element("div").classes("w-full grid grid-cols-1 lg:grid-cols-12 gap-4"):
                with _chart_card(
                    "Tarefas por Status",
                    "Volume operacional em cada coluna do fluxo",
                    classes="lg:col-span-6",
                ):
                    ui.echart(
                        {
                            "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
                            "grid": {"left": 36, "right": 16, "top": 24, "bottom": 36},
                            "xAxis": {
                                "type": "category",
                                "data": [ETAPA_LABELS[e] for e in ETAPA_ORDEM],
                                "axisLabel": {"color": "#475569", "fontSize": 11},
                            },
                            "yAxis": {"type": "value", "minInterval": 1},
                            "series": [
                                {
                                    "name": "Tarefas",
                                    "type": "bar",
                                    "barMaxWidth": 48,
                                    "label": {"show": True, "position": "top", "fontWeight": "bold"},
                                    "data": [
                                        {
                                            "value": dados["tarefas_por_status"][e],
                                            "itemStyle": {"color": ETAPA_COLORS[e], "borderRadius": [6, 6, 0, 0]},
                                        }
                                        for e in ETAPA_ORDEM
                                    ],
                                }
                            ],
                        }
                    ).classes("w-full h-72")

                with _chart_card(
                    "Projetos por Desenvolvedor",
                    "Projetos atribuídos a cada responsável",
                    classes="lg:col-span-6",
                ):
                    devs_ordenados = sorted(dados["proj_por_dev"].items(), key=lambda x: x[1])
                    ui.echart(
                        {
                            "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
                            "grid": {"left": 120, "right": 28, "top": 12, "bottom": 24},
                            "xAxis": {"type": "value", "minInterval": 1},
                            "yAxis": {
                                "type": "category",
                                "data": [d[0] for d in devs_ordenados],
                                "axisLabel": {"color": "#334155", "fontSize": 11},
                            },
                            "series": [
                                {
                                    "name": "Projetos",
                                    "type": "bar",
                                    "barMaxWidth": 28,
                                    "label": {"show": True, "position": "right", "fontWeight": "bold"},
                                    "itemStyle": {"color": "#0F172A", "borderRadius": [0, 6, 6, 0]},
                                    "data": [d[1] for d in devs_ordenados],
                                }
                            ],
                        }
                    ).classes("w-full h-72")

            # Linha 5 — Carga de Tarefas por Dev (Empilhado) + Prioridade das Tarefas
            with ui.element("div").classes("w-full grid grid-cols-1 lg:grid-cols-12 gap-4"):
                with _chart_card(
                    "Carga de Tarefas por Desenvolvedor",
                    "Distribuição por status para identificar gargalos rapidamente",
                    classes="lg:col-span-8",
                ):
                    devs_carga = sorted(
                        dados["carga_dev_status"].keys(),
                        key=lambda d: sum(dados["carga_dev_status"][d].values()),
                    )
                    ui.echart(
                        {
                            "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
                            "legend": {"bottom": 0, "textStyle": {"fontSize": 11}},
                            "grid": {"left": 120, "right": 20, "top": 12, "bottom": 42},
                            "xAxis": {"type": "value", "minInterval": 1},
                            "yAxis": {
                                "type": "category",
                                "data": devs_carga,
                                "axisLabel": {"color": "#334155", "fontSize": 11},
                            },
                            "series": [
                                {
                                    "name": ETAPA_LABELS[e],
                                    "type": "bar",
                                    "stack": "total",
                                    "barMaxWidth": 26,
                                    "itemStyle": {"color": ETAPA_COLORS[e]},
                                    "data": [dados["carga_dev_status"][d].get(e, 0) for d in devs_carga],
                                }
                                for e in ETAPA_ORDEM
                            ],
                        }
                    ).classes("w-full h-72")

                with _chart_card(
                    "Tarefas por Prioridade",
                    "Nível de urgência do backlog",
                    classes="lg:col-span-4",
                ):
                    prio_data = [
                        {
                            "name": p,
                            "value": dados["tarefas_por_prioridade"].get(p, 0),
                            "itemStyle": {"color": PRIORIDADE_COLORS.get(p, "#64748B")},
                        }
                        for p in PRIORIDADE_ORDEM
                        if dados["tarefas_por_prioridade"].get(p, 0) > 0
                    ]
                    ui.echart(
                        {
                            "tooltip": {"trigger": "item", "formatter": "{b}: {c} ({d}%)"},
                            "legend": {"bottom": 0, "textStyle": {"fontSize": 11}},
                            "series": [
                                {
                                    "name": "Prioridade",
                                    "type": "pie",
                                    "radius": ["45%", "72%"],
                                    "center": ["50%", "44%"],
                                    "itemStyle": {"borderRadius": 5, "borderColor": "#fff", "borderWidth": 2},
                                    "label": {"show": True, "formatter": "{c}"},
                                    "data": prio_data or [{"name": "Sem dados", "value": 0}],
                                }
                            ],
                        }
                    ).classes("w-full h-72")

            # Linha 6 — Evolução Mensal + Projetos por Impacto
            with ui.element("div").classes("w-full grid grid-cols-1 lg:grid-cols-12 gap-4"):
                with _chart_card(
                    "Projetos Abertos por Mês",
                    "Ritmo de entrada de novas demandas",
                    classes="lg:col-span-8",
                ):
                    meses = sorted(dados["aberturas_por_mes"].keys())
                    ui.echart(
                        {
                            "tooltip": {"trigger": "axis"},
                            "grid": {"left": 36, "right": 20, "top": 20, "bottom": 32},
                            "xAxis": {"type": "category", "data": meses},
                            "yAxis": {"type": "value", "minInterval": 1},
                            "series": [
                                {
                                    "name": "Projetos",
                                    "type": "line",
                                    "smooth": True,
                                    "symbolSize": 8,
                                    "lineStyle": {"color": "#0EA5E9", "width": 3},
                                    "itemStyle": {"color": "#0EA5E9"},
                                    "areaStyle": {"color": "rgba(14, 165, 233, 0.14)"},
                                    "data": [dados["aberturas_por_mes"][m] for m in meses],
                                }
                            ],
                        }
                    ).classes("w-full h-64")

                with _chart_card(
                    "Projetos por Impacto",
                    "Pessoal, Setor ou Empresa",
                    classes="lg:col-span-4",
                ):
                    impactos = list(dados["proj_por_impacto"].items())
                    ui.echart(
                        {
                            "tooltip": {"trigger": "item", "formatter": "{b}: {c} ({d}%)"},
                            "legend": {"bottom": 0, "textStyle": {"fontSize": 11}},
                            "series": [
                                {
                                    "name": "Impacto",
                                    "type": "pie",
                                    "radius": ["42%", "70%"],
                                    "center": ["50%", "44%"],
                                    "label": {"show": True, "formatter": "{c}"},
                                    "data": [
                                        {"name": k, "value": v} for k, v in impactos
                                    ]
                                    or [{"name": "Sem dados", "value": 0}],
                                }
                            ],
                        }
                    ).classes("w-full h-64")

            # Linha 7 — Atenção aos Prazos (Agrupado por Projeto)
            with _chart_card(
                "Atenção aos Prazos",
                "Tarefas atrasadas ou vencendo nos próximos 7 dias (clique no projeto para abrir)",
            ):
                if not dados["atencao_prazos"]:
                    ui.label("Tudo em dia! Nenhuma tarefa atrasada ou vencendo nos próximos 7 dias.").classes(
                        "text-sm text-emerald-700 font-medium py-2"
                    )
                else:
                    # Agrupa por projeto mantendo ordem crescente de prazo
                    por_projeto: dict[int, dict] = {}
                    for item in sorted(dados["atencao_prazos"], key=lambda x: x["dias"]):
                        pid = item["projeto_id"]
                        if pid not in por_projeto:
                            por_projeto[pid] = {
                                "projeto_id": pid,
                                "projeto_codigo": item["projeto_codigo"],
                                "projeto_nome": item.get("projeto_nome", ""),
                                "tarefas": [],
                            }
                        por_projeto[pid]["tarefas"].append(item)

                    with ui.column().classes("w-full gap-4"):
                        for grupo in por_projeto.values():
                            with ui.column().classes(
                                "w-full rounded-xl border border-slate-200 overflow-hidden gap-0"
                            ):
                                # Cabeçalho do Projeto
                                with ui.row().classes(
                                    "w-full items-center justify-between px-3 py-2 bg-slate-50 "
                                    "cursor-pointer hover:bg-slate-100 border-b border-slate-200"
                                ).on(
                                    "click",
                                    lambda pid=grupo["projeto_id"]: ui.navigate.to(f"/projeto/{pid}"),
                                ):
                                    with ui.row().classes("items-center gap-2"):
                                        ui.label(grupo["projeto_codigo"]).classes(
                                            "text-[11px] font-mono font-bold text-cyan-800 "
                                            "bg-cyan-100 px-2 py-0.5 rounded"
                                        )
                                        ui.label(f"Projeto: {grupo['projeto_nome']}").classes(
                                            "text-sm font-bold text-slate-800"
                                        )
                                    ui.label(f"{len(grupo['tarefas'])} tarefa(s)").classes(
                                        "text-[11px] text-slate-500 font-medium"
                                    )

                                # Tarefas embaixo com traço até o prazo
                                with ui.column().classes("w-full divide-y divide-slate-100 bg-white"):
                                    for item in grupo["tarefas"]:
                                        atrasada = item["dias"] < 0
                                        badge_txt = (
                                            f"{abs(item['dias'])} dia(s) atrasada"
                                            if atrasada
                                            else ("Vence hoje" if item["dias"] == 0 else f"Em {item['dias']} dia(s)")
                                        )
                                        badge_cls = (
                                            "bg-red-50 text-red-700"
                                            if atrasada
                                            else "bg-amber-50 text-amber-700"
                                        )
                                        with ui.row().classes(
                                            "w-full items-center gap-2 py-2 px-4 hover:bg-slate-50 "
                                            "cursor-pointer flex-wrap md:flex-nowrap"
                                        ).on(
                                            "click",
                                            lambda pid=grupo["projeto_id"]: ui.navigate.to(f"/projeto/{pid}"),
                                        ):
                                            ui.label(f"{item['codigo']} — {item['titulo']}").classes(
                                                "text-xs md:text-sm text-slate-700 font-medium shrink-0"
                                            )
                                            # Linha tracejada conectora
                                            ui.element("div").classes(
                                                "hidden md:block flex-1 border-b border-dotted border-slate-300 mx-2"
                                            )
                                            with ui.row().classes("items-center gap-2 shrink-0 ml-auto"):
                                                ui.label(f"Prazo: {item['prazo']}").classes(
                                                    "text-xs text-slate-500 font-mono"
                                                )
                                                ui.label(badge_txt).classes(
                                                    f"text-[11px] font-bold px-2.5 py-0.5 rounded-full {badge_cls}"
                                                )