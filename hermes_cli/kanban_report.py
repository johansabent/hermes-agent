"""Pure PT-BR closeout renderer shared by Telegram and email (REPORT_TEMPLATE_SPEC)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TELEGRAM_MAX_CHARS = 800
_VERDICTS = {
    "completed": "OK", "review_requested": "REVISÃO", "changes_requested": "REVISÃO",
    "blocked": "BLOQUEADA", "block_loop_detected": "BLOQUEADA",
    "gave_up": "FALHOU", "crashed": "FALHOU", "timed_out": "FALHOU",
}
_STATUS = {"completed": "done", "review_requested": "review", "changes_requested": "ready",
           "blocked": "blocked", "block_loop_detected": "triage"}


def verdict_for(kind):
    return _VERDICTS.get(kind)


def _text(value: Any, fallback="") -> str:
    from agent.redact import redact_sensitive_text
    if value is None:
        return fallback
    text = redact_sensitive_text(str(value), force=True, redact_url_credentials=True).strip()
    text = re.sub(r"\{\{[^}]*\}\}", "", text)
    return text if text and text not in {"None", "null"} else fallback


def _line(value, fallback=""):
    return " ".join(_text(value, fallback).split())

def _mobile(value):
    return re.sub(r"(?<![\w:/])(?:/(?:Users|home|private|tmp|var|etc|workspace)/[^\s,;]+|[A-Za-z]:\\[^\s,;]+)",
                  "[local path]", _line(value))


def _items(value):
    if isinstance(value, (list, tuple)):
        return [text for item in value if (text := _text(item))]
    return [_text(value)] if _text(value) else []


def _when(ts):
    ts = ts if ts is not None else datetime.now(timezone.utc).timestamp()
    try:
        local = datetime.fromtimestamp(float(ts), ZoneInfo("America/Sao_Paulo"))
        return local.strftime("%d/%m/%Y %H:%M ") + local.strftime("%z")[:3]
    except ZoneInfoNotFoundError:
        return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%d/%m/%Y %H:%M UTC (fuso local indisponível)")


def build_closeout_report(*, task, board, kind, when_ts=None, summary=None, metadata=None,
                          changed_files=None, errors=None, children=None):
    meta = metadata if isinstance(metadata, Mapping) else {}
    task_id = _line(getattr(task, "id", None), "(sem id)")
    title = _line(getattr(task, "title", None), "(sem título)")
    board = _line(board, "board desconhecido")
    verdict = verdict_for(kind) or "BLOQUEADA"
    when = _when(when_ts)
    summary = _text(summary or getattr(task, "result", None), "Sem resumo registrado. Ver /kanban show.")
    children = [c for c in (children or []) if isinstance(c, Mapping)]
    done = _items(changed_files if changed_files is not None else meta.get("changed_files"))
    done += _items(meta.get("findings"))
    errs = _items(errors) + _items(meta.get("errors"))
    if getattr(task, "last_failure_error", None):
        errs += _items(task.last_failure_error)
    errs = list(dict.fromkeys(errs))
    steps = _items(meta.get("next_steps")) + _items(meta.get("created_cards"))
    artifacts = _items(meta.get("artifacts"))
    status = _STATUS.get(kind, kind)
    head = f"{verdict} [{board}] {task_id} — {title}"
    # Reserve the footer FIRST: long titles/parents can never truncate details or time.
    footer = f"Detalhes: /kanban show {task_id} ({when})"
    parts = [head[:240]]
    if children:
        ok = sum(c.get("status") == "done" for c in children)
        parts += [f"[parent, {ok}/{len(children)} filhas OK]",
                  ("Filhas: " + " · ".join(f"{_line(c.get('id'))} {_line(c.get('status'))}" for c in children))[:180]]
    if kind in {"completed", "review_requested"}:
        parts.append(f"Resumo: {_mobile(summary)[:180]}")
    else:
        parts += [f"Motivo: {_mobile('; '.join(errs) or summary)[:160]}",
                  f"Ação: {_line('; '.join(steps), 'Consultar o board e resolver o impedimento.')[:100]}"]
    if meta.get('reviewer') or meta.get('implementer'):
        parts.append(f"Revisão: {_line(meta.get('reviewer'), '—')} → {_line(meta.get('implementer'), '—')}"[:100])
    if errs and kind in {"completed", "review_requested"}:
        parts.append(f"Aviso: {_line('; '.join(errs))[:100]}")
    telegram = "\n".join(parts)[:max(0, TELEGRAM_MAX_CHARS - len(footer) - 1)] + "\n" + footer
    telegram = telegram.replace("@", "")[:TELEGRAM_MAX_CHARS]
    lines = ["Hermes Kanban — relatório de conclusão", "", f"Board:    {board}",
             f"Tarefa:   {title} ({task_id})",
             f"Tipo:     {'parent' if children else 'unitária'} | Status: {status} | Evento: {kind}",
             f"Quando:   {when}", f"Responsável: {_line(getattr(task, 'assignee', None), '—')}",
             "", "Resumo", summary, "", "Concluído"]
    lines += [f"- {d}" for d in done] or ["—"]
    lines += ["", "Filhas (só parent task)"]
    lines += [f"- {_line(c.get('id'), '?')} ({_line(c.get('status'), '?')}): "
              f"{_line(c.get('title'), '—')} — {_line(c.get('summary'), 'Sem resumo registrado.')}" for c in children] or ["—"]
    lines += ["", "Erros / avisos"] + ([f"- {e}" for e in errs] or ["—"])
    lines += ["", "Próximos passos"] + ([f"- {s}" for s in steps] or ["Nenhum. Arquivar ou reabrir se precisar."])
    lines += ["", "Ver no board", f"  hermes kanban show {task_id} --board {board}",
              f"  (dashboard: abrir board {board} e buscar {task_id})", "", "Artefatos:"]
    lines += [f"- {a}" for a in artifacts] or ["—"]
    lines += ["", "---", "Mensagem automática do Hermes. Responder não reabre a tarefa;",
              f"use /kanban comment {task_id} ou reabra pelo dashboard."]
    return {"telegram": telegram, "email_subject": f"[Hermes Kanban {verdict}] [{board}] {task_id} — {title[:60]}",
            "email_body": "\n".join(lines), "verdict": verdict}
