import base64
import io
import os
from collections import defaultdict
from datetime import date, datetime

import requests
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from database.connection import get_connection
from database.security import decrypt_text


def _parse_date(valor) -> date | None:
    if not valor:
        return None
    try:
        return datetime.strptime(str(valor).strip()[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def _split_names(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [n.strip() for n in str(raw).split(",") if n and n.strip()]


def _decrypt_safe(val) -> str:
    if not val:
        return "Sem descrição informada."
    try:
        return decrypt_text(val) or "Sem descrição informada."
    except Exception:
        return str(val)


def _gerar_pdf_tarefas(nome_dev: str, tarefas: list[dict]) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=36, bottomMargin=36, leftMargin=36, rightMargin=36)
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle("TitleCustom", parent=styles["Heading1"], fontSize=15, textColor=colors.HexColor("#0F172A"))
    sub_style = ParagraphStyle("SubCustom", parent=styles["Normal"], fontSize=9, textColor=colors.HexColor("#475569"))
    proj_style = ParagraphStyle("ProjCustom", parent=styles["Heading3"], fontSize=11, textColor=colors.HexColor("#0E7490"), spaceBefore=10)
    desc_style = ParagraphStyle("DescCustom", parent=styles["Normal"], fontSize=8.5, leading=11, textColor=colors.HexColor("#334155"))

    story = [
        Paragraph("Gestão de Projetos - Sakamoto", title_style),
        Paragraph(
            f"Resumo diário de tarefas — <b>{nome_dev}</b> | Gerado em {date.today().strftime('%d/%m/%Y')}",
            sub_style,
        ),
        Spacer(1, 12),
    ]

    for t in tarefas:
        status_prazo = t["status_prazo"]
        cor_status = "#B91C1C" if t["dias"] is not None and t["dias"] < 0 else "#0F172A"
        story.append(
            Paragraph(f"{t['projeto_codigo']} — {t['projeto_nome']}", proj_style)
        )
        dados_tabela = [
            [
                Paragraph(f"<b>{t['codigo']}</b> — {t['titulo']}", desc_style),
                Paragraph(f"<b>Prazo:</b> {t['prazo_fmt']}", desc_style),
                Paragraph(f"<font color='{cor_status}'><b>{status_prazo}</b></font>", desc_style),
            ],
            [
                Paragraph(f"<b>Etapa:</b> {t['etapa_label']} | <b>Prioridade:</b> {t['prioridade']}", desc_style),
                Paragraph("", desc_style),
                Paragraph("", desc_style),
            ],
            [
                Paragraph(f"<b>Descrição:</b> {t['descricao'].replace(chr(10), '<br/>')}", desc_style),
                Paragraph("", desc_style),
                Paragraph("", desc_style),
            ],
        ]
        tbl = Table(dados_tabela, colWidths=[310, 105, 105])
        tbl.setStyle(
            TableStyle([
                ("SPAN", (0, 1), (2, 1)),
                ("SPAN", (0, 2), (2, 2)),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F5F9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ])
        )
        story.append(tbl)
        story.append(Spacer(1, 6))

    doc.build(story)
    return buffer.getvalue()


def _montar_html_email(nome_dev: str, tarefas: list[dict]) -> str:
    linhas = []
    for t in tarefas:
        atrasada = t["dias"] is not None and t["dias"] < 0
        cor_badge = "#FEE2E2;color:#991B1B" if atrasada else "#FEF3C7;color:#92400E"
        linhas.append(f"""
        <tr>
            <td style="padding:8px;border:1px solid #E2E8F0;"><b>{t['projeto_codigo']}</b><br/><span style="color:#64748B;font-size:11px;">{t['projeto_nome']}</span></td>
            <td style="padding:8px;border:1px solid #E2E8F0;"><b>{t['codigo']}</b> — {t['titulo']}</td>
            <td style="padding:8px;border:1px solid #E2E8F0;text-align:center;">{t['etapa_label']}</td>
            <td style="padding:8px;border:1px solid #E2E8F0;text-align:center;white-space:nowrap;">{t['prazo_fmt']}</td>
            <td style="padding:8px;border:1px solid #E2E8F0;text-align:center;">
                <span style="padding:3px 8px;border-radius:12px;font-size:11px;font-weight:bold;background:{cor_badge};">{t['status_prazo']}</span>
            </td>
        </tr>
        """)

    return f"""
    <div style="font-family:Arial,sans-serif;color:#0F172A;max-width:760px;">
        <h2 style="margin-bottom:4px;">Bom dia, {nome_dev}!</h2>
        <p style="color:#475569;font-size:13px;margin-top:0;">
            Segue o resumo das suas tarefas em aberto, ordenadas pelo <b>prazo mais próximo</b>.
            Em anexo está o <b>PDF completo</b> com a descrição de cada tarefa.
        </p>
        <table style="width:100%;border-collapse:collapse;font-size:13px;">
            <thead>
                <tr style="background:#0F172A;color:#FFFFFF;">
                    <th style="padding:8px;text-align:left;">Projeto</th>
                    <th style="padding:8px;text-align:left;">Tarefa</th>
                    <th style="padding:8px;text-align:center;">Status</th>
                    <th style="padding:8px;text-align:center;">Prazo</th>
                    <th style="padding:8px;text-align:center;">Situação</th>
                </tr>
            </thead>
            <tbody>{''.join(linhas)}</tbody>
        </table>
        <p style="color:#94A3B8;font-size:11px;margin-top:16px;">
            Enviado automaticamente por Gestão de Projetos - Sakamoto.
        </p>
    </div>
    """


def _enviar_brevo(destinatario_email: str, destinatario_nome: str, assunto: str, html: str, pdf_bytes: bytes) -> bool:
    api_key = os.getenv("BREVO_API_KEY", "").strip()
    sender_email = os.getenv("MAIL_FROM", os.getenv("BREVO_SENDER_EMAIL", "")).strip()
    sender_name = os.getenv("APP_NAME", "Gestão de Projetos - Sakamoto")

    if not api_key or not sender_email:
        print("[resumo_diario] BREVO_API_KEY ou MAIL_FROM não configurados.")
        return False

    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": destinatario_email, "name": destinatario_nome}],
        "subject": assunto,
        "htmlContent": html,
        "attachment": [
            {
                "name": f"tarefas_{date.today().strftime('%Y-%m-%d')}.pdf",
                "content": base64.b64encode(pdf_bytes).decode("utf-8"),
            }
        ],
    }
    resp = requests.post(
        "https://api.brevo.com/v3/smtp/email",
        json=payload,
        headers={"api-key": api_key, "Content-Type": "application/json"},
        timeout=20,
    )
    if resp.status_code not in (200, 201, 202):
        print(f"[resumo_diario] Erro Brevo ({resp.status_code}): {resp.text}")
        return False
    return True


def enviar_resumo_diario_desenvolvedores() -> dict:
    """Envia e-mail individual para cada desenvolvedor com tarefas abertas."""
    etapa_labels = {
        "PROJETO": "A Fazer / Backlog",
        "DESENVOLVIMENTO": "Desenvolvimento",
        "FINALIZACAO": "Validação",
    }
    hoje = date.today()

    with get_connection() as conn:
        usuarios = [
            dict(r)
            for r in conn.execute(
                "SELECT nome_completo, email FROM usuarios WHERE ativo = 1"
            ).fetchall()
        ]
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT t.codigo, t.titulo, t.prioridade, t.etapa_atual, t.prazo_previsto,
                       t.descricao_enc,
                       td.desenvolvedores,
                       p.codigo AS projeto_codigo, p.nome AS projeto_nome,
                       pd.desenvolvedor_responsavel
                FROM tarefas t
                JOIN projetos p ON p.id = t.projeto_id
                LEFT JOIN tarefa_detalhes td ON td.tarefa_id = t.id
                LEFT JOIN projeto_detalhes pd ON pd.projeto_id = t.projeto_id
                WHERE t.etapa_atual != 'CONCLUIDA'
                """
            ).fetchall()
        ]

    email_por_nome = {u["nome_completo"].strip().lower(): (u["nome_completo"], u["email"]) for u in usuarios}
    tarefas_por_dev: dict[str, list[dict]] = defaultdict(list)

    for r in rows:
        prazo = _parse_date(r.get("prazo_previsto"))
        dias = (prazo - hoje).days if prazo else None
        if dias is None:
            status_prazo = "Sem prazo"
        elif dias < 0:
            status_prazo = f"{abs(dias)} dia(s) atrasada"
        elif dias == 0:
            status_prazo = "Vence hoje"
        else:
            status_prazo = f"Em {dias} dia(s)"

        item = {
            "projeto_codigo": r["projeto_codigo"],
            "projeto_nome": r["projeto_nome"],
            "codigo": r["codigo"],
            "titulo": r["titulo"],
            "prioridade": r.get("prioridade") or "Média",
            "etapa_label": etapa_labels.get(r["etapa_atual"], r["etapa_atual"]),
            "prazo": prazo,
            "prazo_fmt": prazo.strftime("%d/%m/%Y") if prazo else "—",
            "dias": dias,
            "status_prazo": status_prazo,
            "descricao": _decrypt_safe(r.get("descricao_enc")),
        }

        devs = _split_names(r.get("desenvolvedores")) or _split_names(r.get("desenvolvedor_responsavel"))
        for d in devs:
            tarefas_por_dev[d.strip().lower()].append(item)

    enviados = 0
    for chave_dev, lista in tarefas_por_dev.items():
        if chave_dev not in email_por_nome:
            continue
        nome_dev, email_dev = email_por_nome[chave_dev]
        # Ordena por prazo crescente (tarefas sem prazo vão para o final)
        lista.sort(key=lambda x: (x["prazo"] is None, x["prazo"] or date.max))

        html = _montar_html_email(nome_dev, lista)
        pdf_bytes = _gerar_pdf_tarefas(nome_dev, lista)
        assunto = f"[Gestão Projetos] Resumo Diário — {len(lista)} tarefa(s) em aberto ({hoje.strftime('%d/%m/%Y')})"
        if _enviar_brevo(email_dev, nome_dev, assunto, html, pdf_bytes):
            enviados += 1

    return {"enviados": enviados, "devs_com_tarefas": len(tarefas_por_dev)}