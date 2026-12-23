import hashlib
import uuid
from datetime import datetime, date
from pathlib import Path
import streamlit as st
import config
from database.connection import get_connection
from database.security import encrypt_text, decrypt_text
from auth.permissions import require_permission, has_permission
from auth.users import list_users
from services.audit import log_audit, log_task_history
from services.time_calculation import (
    now_iso,
    open_stage_timer,
    close_open_stage_timers,
    calculate_task_times,
)
from modules.projects import list_projects
# No topo do arquivo modules/tasks.py:
from database.connection import get_connection, is_postgres
from services.notifications import notify_task_assigned


def _generate_task_code(conn) -> str:
    row = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 AS next_id FROM tarefas").fetchone()
    return f"TASK-{int(row['next_id']):04d}"


def is_task_assigned_to(conn, tarefa_id: int, usuario_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM desenvolvedores_tarefas WHERE tarefa_id = ? AND usuario_id = ?",
        (tarefa_id, usuario_id),
    ).fetchone()
    return row is not None


def _ensure_can_modify_task(conn, actor: dict, tarefa_id: int) -> None:
    if has_permission(actor, "tarefas:editar_qualquer"):
        return
    if has_permission(actor, "tarefas:atualizar_propria") and is_task_assigned_to(conn, tarefa_id, actor["id"]):
        return
    raise PermissionError("Você não tem permissão para alterar esta tarefa.")


def create_task(
    actor: dict,
    projeto_id: int,
    titulo: str,
    descricao: str,
    solicitante: str,
    prioridade: str,
    categoria: str,
    prazo_previsto: str | None,
    dev_ids: list[int],
    etapa_inicial: str = "PROJETO",
    observacoes: str = "",
) -> tuple[int, str]:
    require_permission(actor, "tarefas:criar")
    if not titulo.strip():
        raise ValueError("Informe o título da tarefa.")
    if etapa_inicial not in ("PROJETO", "DESENVOLVIMENTO", "FINALIZACAO"):
        etapa_inicial = "PROJETO"

    ts = now_iso()
    unique_dev_ids = list(set(dev_ids))

    with get_connection() as conn:
        codigo = _generate_task_code(conn)
        data_dev = ts if etapa_inicial == "DESENVOLVIMENTO" else None
        data_fin = ts if etapa_inicial == "FINALIZACAO" else None

        cursor = conn.execute(
            """
            INSERT INTO tarefas (
                codigo, projeto_id, titulo, descricao_enc, solicitante, prioridade,
                categoria, etapa_atual, percentual_conclusao, observacoes_enc,
                ciclo_atual, data_cadastro, data_entrada_dev, data_entrada_finalizacao,
                prazo_previsto, ultima_atualizacao, criado_por
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 1, ?, ?, ?, ?, ?, ?)
            """,
            (
                codigo,
                projeto_id,
                titulo.strip(),
                encrypt_text(descricao.strip()) if descricao else None,
                solicitante.strip() if solicitante else None,
                prioridade,
                categoria,
                etapa_inicial,
                encrypt_text(observacoes.strip()) if observacoes else None,
                ts,
                data_dev,
                data_fin,
                prazo_previsto,
                ts,
                actor["id"],
            ),
        )
        tarefa_id = cursor.lastrowid

        for uid in unique_dev_ids:
            if is_postgres():
                conn.execute(
                    """
                    INSERT INTO desenvolvedores_tarefas (tarefa_id, usuario_id, atribuido_em)
                    VALUES (?, ?, ?)
                    ON CONFLICT DO NOTHING
                    """,
                    (tarefa_id, uid, ts),
                )
            else:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO desenvolvedores_tarefas (tarefa_id, usuario_id, atribuido_em)
                    VALUES (?, ?, ?)
                    """,
                    (tarefa_id, uid, ts),
                )

        open_stage_timer(conn, tarefa_id, etapa_inicial, ciclo=1, inicio_em=ts)

        conn.execute(
            """
            INSERT INTO movimentacoes (tarefa_id, usuario_id, etapa_origem, etapa_destino, ciclo, motivo_enc, data_hora)
            VALUES (?, ?, NULL, ?, 1, ?, ?)
            """,
            (tarefa_id, actor["id"], etapa_inicial, encrypt_text("Cadastro inicial da tarefa"), ts),
        )

        log_task_history(
            tarefa_id=tarefa_id,
            usuario_id=actor["id"],
            tipo_movimentacao="CADASTRO",
            etapa_anterior=None,
            nova_etapa=etapa_inicial,
            descricao=f"Tarefa {codigo} cadastrada por {actor['nome_completo']} na etapa {etapa_inicial}.",
            percentual=0,
            conn=conn,
        )
        log_audit(
            acao="TAREFA_CRIADA",
            entidade="tarefas",
            usuario_id=actor["id"],
            entidade_id=tarefa_id,
            detalhes=f"{codigo} criada ({prioridade} / {etapa_inicial}).",
            conn=conn,
        )

        emails = []
        if unique_dev_ids:
            placeholders = ",".join("?" for _ in unique_dev_ids)
            emails = [
                r["email"]
                for r in conn.execute(
                    f"SELECT email FROM usuarios WHERE id IN ({placeholders}) AND ativo = 1",
                    unique_dev_ids,
                ).fetchall()
            ]
        proj_row = conn.execute(
            "SELECT codigo, nome FROM projetos WHERE id = ?", (projeto_id,)
        ).fetchone()
        proj_label = f"{proj_row['codigo']} — {proj_row['nome']}" if proj_row else str(projeto_id)

    if emails:
        notify_task_assigned(
            recipients=emails,
            tarefa_codigo=codigo,
            tarefa_titulo=titulo.strip(),
            projeto_label=proj_label,
            descricao=descricao.strip() if descricao else "",
            prioridade=prioridade,
            categoria=categoria,
            prazo_previsto=prazo_previsto,
            atribuido_por=actor["nome_completo"],
            actor_id=actor["id"],
            tarefa_id=tarefa_id,
        )

    return tarefa_id, codigo


def move_task_stage(
    actor: dict,
    tarefa_id: int,
    nova_etapa: str,
    motivo: str = "",
    resultado_entrega: str = "",
    validador_id: int | None = None,
) -> None:
    """Movimenta a tarefa preservando histórico, acumulando tempo e suportando reabertura."""
    if nova_etapa not in config.STAGES:
        raise ValueError(f"Etapa inválida: {nova_etapa}")

    ts = now_iso()
    with get_connection() as conn:
        _ensure_can_modify_task(conn, actor, tarefa_id)
        row = conn.execute("SELECT * FROM tarefas WHERE id = ?", (tarefa_id,)).fetchone()
        if not row:
            raise ValueError("Tarefa não encontrada.")

        etapa_anterior = row["etapa_atual"]
        if etapa_anterior == nova_etapa:
            return

        ciclo = int(row["ciclo_atual"])
        is_reopening = etapa_anterior == "CONCLUIDA" or (
            etapa_anterior == "FINALIZACAO" and nova_etapa == "DESENVOLVIMENTO"
        )
        if is_reopening:
            if not has_permission(actor, "tarefas:reabrir") and etapa_anterior == "CONCLUIDA":
                raise PermissionError("Apenas Admin ou Gestor pode reabrir tarefas concluídas.")
            ciclo += 1

        close_open_stage_timers(conn, tarefa_id, fim_em=ts)
        if nova_etapa in ("PROJETO", "DESENVOLVIMENTO", "FINALIZACAO"):
            open_stage_timer(conn, tarefa_id, nova_etapa, ciclo=ciclo, inicio_em=ts)

        data_dev = row["data_entrada_dev"] or (ts if nova_etapa == "DESENVOLVIMENTO" else None)
        data_fin = row["data_entrada_finalizacao"] or (ts if nova_etapa == "FINALIZACAO" else None)
        data_conclusao = ts if nova_etapa == "CONCLUIDA" else (None if is_reopening else row["data_conclusao"])
        pct = 100 if nova_etapa == "CONCLUIDA" else row["percentual_conclusao"]

        conn.execute(
            """
            UPDATE tarefas
            SET etapa_atual = ?,
                ciclo_atual = ?,
                percentual_conclusao = ?,
                data_entrada_dev = ?,
                data_entrada_finalizacao = ?,
                data_conclusao = ?,
                validador_id = COALESCE(?, validador_id),
                resultado_entrega_enc = COALESCE(?, resultado_entrega_enc),
                ultima_atualizacao = ?
            WHERE id = ?
            """,
            (
                nova_etapa,
                ciclo,
                pct,
                data_dev,
                data_fin,
                data_conclusao,
                validador_id,
                encrypt_text(resultado_entrega.strip()) if resultado_entrega.strip() else None,
                ts,
                tarefa_id,
            ),
        )

        tipo = "REABERTURA" if etapa_anterior == "CONCLUIDA" else "MOVIMENTACAO"
        desc = f"Movida de {etapa_anterior} para {nova_etapa} (Ciclo {ciclo})."
        if motivo.strip():
            desc += f" Observação: {motivo.strip()}"

        conn.execute(
            """
            INSERT INTO movimentacoes (tarefa_id, usuario_id, etapa_origem, etapa_destino, ciclo, motivo_enc, data_hora)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (tarefa_id, actor["id"], etapa_anterior, nova_etapa, ciclo, encrypt_text(motivo.strip() or desc), ts),
        )
        log_task_history(
            tarefa_id=tarefa_id,
            usuario_id=actor["id"],
            tipo_movimentacao=tipo,
            etapa_anterior=etapa_anterior,
            nova_etapa=nova_etapa,
            descricao=desc,
            percentual=pct,
            conn=conn,
        )
        log_audit(
            acao=tipo,
            entidade="tarefas",
            usuario_id=actor["id"],
            entidade_id=tarefa_id,
            detalhes=f"{row['codigo']}: {etapa_anterior} -> {nova_etapa} (ciclo {ciclo})",
            conn=conn,
        )


def register_task_progress(
    actor: dict,
    tarefa_id: int,
    percentual: int,
    etapa_tecnica: str,
    impedimento: str,
    descricao_evolucao: str,
) -> None:
    ts = now_iso()
    with get_connection() as conn:
        _ensure_can_modify_task(conn, actor, tarefa_id)
        row = conn.execute("SELECT etapa_atual, codigo FROM tarefas WHERE id = ?", (tarefa_id,)).fetchone()
        if not row:
            raise ValueError("Tarefa não encontrada.")

        conn.execute(
            """
            UPDATE tarefas
            SET percentual_conclusao = ?,
                etapa_tecnica = ?,
                impedimento_enc = ?,
                ultima_atualizacao = ?
            WHERE id = ?
            """,
            (
                int(percentual),
                etapa_tecnica.strip() if etapa_tecnica else None,
                encrypt_text(impedimento.strip()) if impedimento.strip() else None,
                ts,
                tarefa_id,
            ),
        )
        log_task_history(
            tarefa_id=tarefa_id,
            usuario_id=actor["id"],
            tipo_movimentacao="ATUALIZACAO",
            etapa_anterior=row["etapa_atual"],
            nova_etapa=row["etapa_atual"],
            descricao=descricao_evolucao.strip() or f"Progresso atualizado para {percentual}%.",
            percentual=int(percentual),
            conn=conn,
        )
        if impedimento.strip():
            conn.execute(
                """
                INSERT INTO comentarios (tarefa_id, usuario_id, tipo, conteudo_enc, criado_em)
                VALUES (?, ?, 'IMPEDIMENTO', ?, ?)
                """,
                (tarefa_id, actor["id"], encrypt_text(impedimento.strip()), ts),
            )
        log_audit(
            acao="TAREFA_EVOLUCAO",
            entidade="tarefas",
            usuario_id=actor["id"],
            entidade_id=tarefa_id,
            detalhes=f"{row['codigo']}: progresso={percentual}%",
            conn=conn,
        )


def update_task_assignees(actor: dict, tarefa_id: int, dev_ids: list[int]) -> None:
    require_permission(actor, "tarefas:editar_qualquer")
    ts = now_iso()
    with get_connection() as conn:
        current = {
            r["usuario_id"]
            for r in conn.execute("SELECT usuario_id FROM desenvolvedores_tarefas WHERE tarefa_id = ?", (tarefa_id,)).fetchall()
        }
        new_set = set(dev_ids)
        added = new_set - current
        removed = current - new_set

        conn.execute("DELETE FROM desenvolvedores_tarefas WHERE tarefa_id = ?", (tarefa_id,))
        for uid in new_set:
            conn.execute(
                "INSERT INTO desenvolvedores_tarefas (tarefa_id, usuario_id, atribuido_em) VALUES (?, ?, ?)",
                (tarefa_id, uid, ts),
            )

        if added or removed:
            users_map = {r["id"]: r["nome_completo"] for r in conn.execute("SELECT id, nome_completo FROM usuarios").fetchall()}
            parts = []
            if added:
                parts.append("Adicionados: " + ", ".join(users_map.get(i, str(i)) for i in added))
            if removed:
                parts.append("Removidos: " + ", ".join(users_map.get(i, str(i)) for i in removed))
            msg = " | ".join(parts)
            log_task_history(tarefa_id, actor["id"], "RESPONSAVEIS", msg, conn=conn)
            log_audit("TAREFA_RESPONSAVEIS", "tarefas", actor["id"], tarefa_id, msg, conn=conn)
        new_emails = []
        t_row = None
        if added:
            placeholders = ",".join("?" for _ in added)
            new_emails = [
                r["email"]
                for r in conn.execute(
                    f"SELECT email FROM usuarios WHERE id IN ({placeholders}) AND ativo = 1",
                    list(added),
                ).fetchall()
            ]
            t_row = conn.execute(
                """
                SELECT t.codigo, t.titulo, t.descricao_enc, t.prioridade, t.categoria, t.prazo_previsto,
                       p.codigo AS p_cod, p.nome AS p_nome
                FROM tarefas t JOIN projetos p ON p.id = t.projeto_id
                WHERE t.id = ?
                """,
                (tarefa_id,),
            ).fetchone()

    if new_emails and t_row:
        notify_task_assigned(
            recipients=new_emails,
            tarefa_codigo=t_row["codigo"],
            tarefa_titulo=t_row["titulo"],
            projeto_label=f"{t_row['p_cod']} — {t_row['p_nome']}",
            descricao=decrypt_text(t_row["descricao_enc"]) or "",
            prioridade=t_row["prioridade"],
            categoria=t_row["categoria"],
            prazo_previsto=t_row["prazo_previsto"],
            atribuido_por=actor["nome_completo"],
            actor_id=actor["id"],
            tarefa_id=tarefa_id,
        )


def add_comment(actor: dict, tarefa_id: int, conteudo: str, tipo: str = "COMENTARIO") -> None:
    if not conteudo.strip():
        return
    with get_connection() as conn:
        _ensure_can_modify_task(conn, actor, tarefa_id)
        ts = now_iso()
        conn.execute(
            "INSERT INTO comentarios (tarefa_id, usuario_id, tipo, conteudo_enc, criado_em) VALUES (?, ?, ?, ?, ?)",
            (tarefa_id, actor["id"], tipo, encrypt_text(conteudo.strip()), ts),
        )
        log_task_history(tarefa_id, actor["id"], tipo, f"{tipo}: {conteudo.strip()}", conn=conn)


def save_attachment(actor: dict, tarefa_id: int, uploaded_file) -> None:
    """Salva anexo em storage/ com nome UUID4 e registra hash SHA-256."""
    with get_connection() as conn:
        _ensure_can_modify_task(conn, actor, tarefa_id)
        raw_bytes = uploaded_file.getvalue()
        ext = Path(uploaded_file.name).suffix.lower()
        stored_name = f"{uuid.uuid4().hex}{ext}"
        dest_path = config.STORAGE_DIR / stored_name
        dest_path.write_bytes(raw_bytes)
        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()

        conn.execute(
            """
            INSERT INTO anexos (tarefa_id, nome_original, nome_armazenado, tamanho_bytes, sha256_hash, enviado_por, enviado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (tarefa_id, uploaded_file.name, stored_name, len(raw_bytes), sha256_hex, actor["id"], now_iso()),
        )
        log_task_history(tarefa_id, actor["id"], "ANEXO", f"Arquivo anexado: {uploaded_file.name}", conn=conn)


def fetch_tasks(actor: dict, search: str = "") -> list[dict]:
    """Busca tarefas respeitando RBAC (DEV vê apenas as suas atribuídas)."""
    with get_connection() as conn:
        where_clauses = []
        params: list = []

        if not has_permission(actor, "tarefas:ver_todas"):
            where_clauses.append(
                "EXISTS (SELECT 1 FROM desenvolvedores_tarefas dt2 WHERE dt2.tarefa_id = t.id AND dt2.usuario_id = ?)"
            )
            params.append(actor["id"])

        if search.strip():
            like = f"%{search.strip()}%"
            where_clauses.append("(t.codigo LIKE ? OR t.titulo LIKE ? OR p.nome LIKE ?)")
            params.extend([like, like, like])

        agg_devs = (
            "STRING_AGG(DISTINCT ud.nome_completo, ', ')"
            if is_postgres()
            else "GROUP_CONCAT(DISTINCT ud.nome_completo)"
        )

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        rows = conn.execute(
            f"""
            SELECT
                t.*,
                p.nome AS projeto_nome,
                p.codigo AS projeto_codigo,
                uc.nome_completo AS criado_por_nome,
                uv.nome_completo AS validador_nome,
                {agg_devs} AS responsaveis
            FROM tarefas t
            JOIN projetos p ON p.id = t.projeto_id
            LEFT JOIN usuarios uc ON uc.id = t.criado_por
            LEFT JOIN usuarios uv ON uv.id = t.validador_id
            LEFT JOIN desenvolvedores_tarefas dt ON dt.tarefa_id = t.id
            LEFT JOIN usuarios ud ON ud.id = dt.usuario_id
            {where_sql}
            GROUP BY t.id, p.nome, p.codigo, uc.nome_completo, uv.nome_completo
            ORDER BY t.id DESC
            """,
            params,
        ).fetchall()

        results = []
        today_str = date.today().strftime("%Y-%m-%d")
        for r in rows:
            item = dict(r)
            item["descricao"] = decrypt_text(item.pop("descricao_enc", None)) or ""
            item["impedimento"] = decrypt_text(item.pop("impedimento_enc", None)) or ""
            item["observacoes"] = decrypt_text(item.pop("observacoes_enc", None)) or ""
            item["resultado_entrega"] = decrypt_text(item.pop("resultado_entrega_enc", None)) or ""
            item["tempos"] = calculate_task_times(item["id"], conn=conn)
            item["atrasada"] = bool(
                item["prazo_previsto"]
                and item["prazo_previsto"] < today_str
                and item["etapa_atual"] != "CONCLUIDA"
            )
            results.append(item)
        return results


def render_task_detail_panel(actor: dict, tarefa_id: int) -> None:
    """Painel de detalhes da tarefa (observações, evolução, responsáveis, linha do tempo, comentários e anexos)."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT t.*, p.nome AS projeto_nome, p.codigo AS projeto_codigo
            FROM tarefas t
            JOIN projetos p ON p.id = t.projeto_id
            WHERE t.id = ?
            """,
            (tarefa_id,),
        ).fetchone()
        if not row:
            st.warning("Tarefa não encontrada.")
            return

        dev_ids = [
            r["usuario_id"]
            for r in conn.execute(
                "SELECT usuario_id FROM desenvolvedores_tarefas WHERE tarefa_id = ?",
                (tarefa_id,),
            ).fetchall()
        ]
        hist_rows = conn.execute(
            """
            SELECT h.*, u.nome_completo AS usuario_nome
            FROM historico_tarefas h
            JOIN usuarios u ON u.id = h.usuario_id
            WHERE h.tarefa_id = ?
            ORDER BY h.id DESC
            """,
            (tarefa_id,),
        ).fetchall()
        comm_rows = conn.execute(
            """
            SELECT c.*, u.nome_completo AS usuario_nome
            FROM comentarios c
            JOIN usuarios u ON u.id = c.usuario_id
            WHERE c.tarefa_id = ?
            ORDER BY c.id DESC
            """,
            (tarefa_id,),
        ).fetchall()
        anexos_rows = conn.execute(
            "SELECT * FROM anexos WHERE tarefa_id = ? ORDER BY id DESC", (tarefa_id,)
        ).fetchall()
        tempos = calculate_task_times(tarefa_id, conn=conn)

    st.markdown(f"### {row['codigo']} — {row['titulo']}")
    st.caption(
        f"Projeto: {row['projeto_codigo']} - {row['projeto_nome']}  |  "
        f"Etapa atual: **{row['etapa_atual']}**  |  Ciclo: **{row['ciclo_atual']}**"
    )

    tc1, tc2, tc3, tc4, tc5 = st.columns(5)
    tc1.metric("Fila (Projeto)", tempos["PROJETO"]["texto"], f"{tempos['PROJETO']['horas']} h")
    tc2.metric("Desenvolvimento", tempos["DESENVOLVIMENTO"]["texto"], f"{tempos['DESENVOLVIMENTO']['horas']} h")
    tc3.metric("Finalização", tempos["FINALIZACAO"]["texto"], f"{tempos['FINALIZACAO']['horas']} h")
    tc4.metric("Efetivo Trabalhado", tempos["EFETIVO"]["texto"], f"{tempos['EFETIVO']['dias']} d")
    tc5.metric("Lead Time Total", tempos["TOTAL"]["texto"], f"{tempos['TOTAL']['dias']} d")

    t_info, t_hist, t_comm, t_files = st.tabs(
        ["Evolução & Responsáveis", "Linha do Tempo", "Comentários", "Anexos"]
    )

    with t_info:
        st.write("**Descrição:**", decrypt_text(row["descricao_enc"]) or "*Sem descrição.*")
        obs_atual = decrypt_text(row["observacoes_enc"]) or ""
        if obs_atual:
            st.write("**Observações iniciais:**", obs_atual)

        with st.form(f"evo_{tarefa_id}"):
            etapa_tec = st.text_input("Etapa técnica atual", value=row["etapa_tecnica"] or "")
            impedimento = st.text_area(
                "Impedimentos (opcional)",
                value=decrypt_text(row["impedimento_enc"]) or "",
                height=70,
            )
            nota = st.text_area(
                "Observação / Evolução *",
                placeholder="Ex: Modelo estrela criado no Power BI e medidas DAX validadas.",
                height=80,
            )
            if st.form_submit_button("Registrar Evolução", type="primary"):
                try:
                    register_task_progress(
                        actor,
                        tarefa_id,
                        int(row["percentual_conclusao"] or 0),
                        etapa_tec,
                        impedimento,
                        nota,
                    )
                    st.success("Evolução registrada no histórico!")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

        if has_permission(actor, "tarefas:editar_qualquer"):
            users = list_users(actor, only_active=True)
            id_to_label = {u["id"]: f"{u['nome_completo']} ({u['perfil']})" for u in users}
            label_to_id = {v: k for k, v in id_to_label.items()}
            default_labels = [id_to_label[i] for i in dev_ids if i in id_to_label]
            with st.form(f"devs_{tarefa_id}"):
                new_labels = st.multiselect(
                    "Desenvolvedores responsáveis pela tarefa",
                    list(label_to_id.keys()),
                    default=default_labels,
                )
                if st.form_submit_button("Atualizar Responsáveis"):
                    try:
                        update_task_assignees(actor, tarefa_id, [label_to_id[l] for l in new_labels])
                        st.success("Responsáveis atualizados e auditados!")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

    with t_hist:
        for h in hist_rows:
            desc = decrypt_text(h["descricao_enc"]) or ""
            st.markdown(
                f"""
                <div class="timeline-item">
                    <div class="timeline-date">{h['registrado_em']} — {h['usuario_nome']} ({h['tipo_movimentacao']})</div>
                    <div class="timeline-body">{desc}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    with t_comm:
        with st.form(f"comm_{tarefa_id}", clear_on_submit=True):
            tipo_c = st.selectbox("Tipo", ["COMENTARIO", "IMPEDIMENTO", "ATUALIZACAO"])
            texto_c = st.text_area("Mensagem", height=80)
            if st.form_submit_button("Publicar"):
                try:
                    add_comment(actor, tarefa_id, texto_c, tipo=tipo_c)
                    st.success("Comentário adicionado.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
        for c in comm_rows:
            st.markdown(f"**{c['usuario_nome']}** (`{c['tipo']}` — {c['criado_em']})")
            st.write(decrypt_text(c["conteudo_enc"]) or "")
            st.divider()

    with t_files:
        uploaded = st.file_uploader(
            "Enviar anexo (PDF, DOC, Excel, imagem...)",
            type=["pdf", "doc", "docx", "xls", "xlsx", "csv", "txt", "png", "jpg", "jpeg"],
            key=f"up_{tarefa_id}",
        )
        if uploaded is not None and st.button("Salvar Anexo", key=f"btn_up_{tarefa_id}"):
            try:
                save_attachment(actor, tarefa_id, uploaded)
                st.success("Arquivo salvo com hash SHA-256.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

        for ax in anexos_rows:
            fpath = config.STORAGE_DIR / ax["nome_armazenado"]
            col_a, col_b = st.columns([4, 1])
            col_a.write(
                f"📎 **{ax['nome_original']}** ({round(ax['tamanho_bytes']/1024, 1)} KB) — {ax['enviado_em']}"
            )
            if fpath.exists():
                col_b.download_button(
                    "Baixar",
                    data=fpath.read_bytes(),
                    file_name=ax["nome_original"],
                    key=f"dl_{ax['id']}",
                )


def render_tasks_page(user: dict) -> None:
    st.title("✅ Tarefas e Demandas")
    can_create = has_permission(user, "tarefas:criar")
    tab_names = ["Consultar & Gerenciar"]
    if can_create:
        tab_names.append("Nova Tarefa")
    tabs = st.tabs(tab_names)

    with tabs[0]:
        search = st.text_input("Pesquisa rápida (código, título ou projeto)", placeholder="Ex: TASK-0001 ou Power BI")
        tarefas = fetch_tasks(user, search=search)
        if not tarefas:
            st.info("Nenhuma tarefa encontrada.")
        else:
            options = {
                f"{t['codigo']} | {t['titulo']} [{t['etapa_atual']}]": t["id"]
                for t in tarefas
            }
            selected_label = st.selectbox("Selecione uma tarefa para abrir os detalhes", list(options.keys()))
            render_task_detail_panel(user, options[selected_label])

    if can_create and len(tabs) > 1:
        with tabs[1]:
            projetos = list_projects(user)
            if not projetos:
                st.warning("Cadastre primeiro um projeto na aba Projetos.")
                return
            proj_map = {f"{p['codigo']} — {p['nome']}": p["id"] for p in projetos}
            users = list_users(user, only_active=True)
            user_map = {f"{u['nome_completo']} ({u['perfil']})": u["id"] for u in users}

            with st.form("form_nova_tarefa", clear_on_submit=True):
                c1, c2 = st.columns([2, 1])
                with c1:
                    titulo = st.text_input("Título da tarefa *")
                with c2:
                    projeto_lbl = st.selectbox("Projeto relacionado *", list(proj_map.keys()))

                descricao = st.text_area("Descrição detalhada", height=110)

                c3, c4, c5, c6 = st.columns(4)
                with c3:
                    solicitante = st.text_input("Solicitante")
                with c4:
                    prioridade = st.selectbox("Prioridade", config.PRIORIDADES, index=1)
                with c5:
                    categoria = st.selectbox("Categoria", config.CATEGORIAS_TAREFA)
                with c6:
                    etapa_inicial = st.selectbox("Etapa inicial", ["PROJETO", "DESENVOLVIMENTO", "FINALIZACAO"])

                c7, c8 = st.columns(2)
                with c7:
                    prazo = st.date_input("Prazo previsto", value=date.today())
                with c8:
                    devs_sel = st.multiselect("Desenvolvedores responsáveis (1 ou mais)", list(user_map.keys()))

                obs = st.text_area("Observações adicionais", height=70)
                if st.form_submit_button("Cadastrar Tarefa", type="primary"):
                    try:
                        tid, code = create_task(
                            actor=user,
                            projeto_id=proj_map[projeto_lbl],
                            titulo=titulo,
                            descricao=descricao,
                            solicitante=solicitante,
                            prioridade=prioridade,
                            categoria=categoria,
                            prazo_previsto=prazo.strftime("%Y-%m-%d"),
                            dev_ids=[user_map[d] for d in devs_sel],
                            etapa_inicial=etapa_inicial,
                            observacoes=obs,
                        )
                        st.success(f"Tarefa {code} criada com sucesso! (ID #{tid})")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Erro ao cadastrar tarefa: {exc}")