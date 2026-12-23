from datetime import datetime
from database.connection import get_connection

ISO_FMT = "%Y-%m-%d %H:%M:%S"


def parse_iso(dt_str: str | None) -> datetime | None:
    if not dt_str:
        return None
    try:
        return datetime.strptime(dt_str[:19], ISO_FMT)
    except ValueError:
        return None


def now_iso() -> str:
    return datetime.now().strftime(ISO_FMT)


def format_duration(seconds: float) -> str:
    """Formata segundos em string legível (ex: '2d 04h 15m' ou '05h 30m')."""
    total_sec = max(0, int(round(seconds)))
    days, rem = divmod(total_sec, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60

    if days > 0:
        return f"{days}d {hours:02d}h {minutes:02d}m"
    return f"{hours:02d}h {minutes:02d}m"


def seconds_to_days_hours(seconds: float) -> dict:
    sec = max(0.0, float(seconds))
    return {
        "segundos": sec,
        "horas": round(sec / 3600.0, 2),
        "dias": round(sec / 86400.0, 2),
        "texto": format_duration(sec),
    }


def open_stage_timer(conn, tarefa_id: int, etapa: str, ciclo: int, inicio_em: str | None = None) -> None:
    """Abre um novo intervalo cronometrado para a etapa."""
    if etapa not in ("PROJETO", "DESENVOLVIMENTO", "FINALIZACAO"):
        return
    conn.execute(
        """
        INSERT INTO registros_tempo (tarefa_id, etapa, ciclo, inicio_em, fim_em, duracao_segundos)
        VALUES (?, ?, ?, ?, NULL, NULL)
        """,
        (tarefa_id, etapa, ciclo, inicio_em or now_iso()),
    )


def close_open_stage_timers(conn, tarefa_id: int, fim_em: str | None = None) -> None:
    """Fecha qualquer intervalo aberto da tarefa calculando a duração exata em segundos."""
    end_str = fim_em or now_iso()
    end_dt = parse_iso(end_str) or datetime.now()

    open_rows = conn.execute(
        """
        SELECT id, inicio_em
        FROM registros_tempo
        WHERE tarefa_id = ? AND fim_em IS NULL
        """,
        (tarefa_id,),
    ).fetchall()

    for row in open_rows:
        start_dt = parse_iso(row["inicio_em"]) or end_dt
        duration = max(0, int((end_dt - start_dt).total_seconds()))
        conn.execute(
            """
            UPDATE registros_tempo
            SET fim_em = ?, duracao_segundos = ?
            WHERE id = ?
            """,
            (end_str, duration, row["id"]),
        )


def calculate_task_times(tarefa_id: int, conn=None) -> dict:
    """
    Retorna tempos acumulados (fechados + em andamento) por etapa,
    além de tempo efetivo trabalhado e lead time total da tarefa.
    """
    now = datetime.now()

    def _run(c):
        task_row = c.execute(
            "SELECT data_cadastro, data_conclusao FROM tarefas WHERE id = ?",
            (tarefa_id,),
        ).fetchone()
        if not task_row:
            return {}

        timer_rows = c.execute(
            """
            SELECT etapa, inicio_em, fim_em, duracao_segundos
            FROM registros_tempo
            WHERE tarefa_id = ?
            """,
            (tarefa_id,),
        ).fetchall()

        totals = {"PROJETO": 0.0, "DESENVOLVIMENTO": 0.0, "FINALIZACAO": 0.0}
        for r in timer_rows:
            etapa = r["etapa"]
            if r["fim_em"] is not None and r["duracao_segundos"] is not None:
                totals[etapa] += float(r["duracao_segundos"])
            else:
                start_dt = parse_iso(r["inicio_em"])
                if start_dt:
                    totals[etapa] += max(0.0, (now - start_dt).total_seconds())

        start_task = parse_iso(task_row["data_cadastro"])
        end_task = parse_iso(task_row["data_conclusao"]) or now
        lead_time_sec = max(0.0, (end_task - start_task).total_seconds()) if start_task else 0.0
        efetivo_sec = totals["DESENVOLVIMENTO"] + totals["FINALIZACAO"]

        return {
            "PROJETO": seconds_to_days_hours(totals["PROJETO"]),
            "DESENVOLVIMENTO": seconds_to_days_hours(totals["DESENVOLVIMENTO"]),
            "FINALIZACAO": seconds_to_days_hours(totals["FINALIZACAO"]),
            "EFETIVO": seconds_to_days_hours(efetivo_sec),
            "TOTAL": seconds_to_days_hours(lead_time_sec),
        }

    if conn is not None:
        return _run(conn)

    with get_connection() as local_conn:
        return _run(local_conn)