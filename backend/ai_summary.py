"""
AI End-of-Day Productivity Summary Engine.

Generates a 2-3 sentence LLM-powered productivity summary for each
employee at end of day. Uses LangChain LCEL (LangChain Expression
Language) with ChatOllama (default, on-premise) or ChatGroq (cloud).

The scheduler loop runs inside FastAPI's startup lifecycle, checking
once per minute whether it's time to generate reports. Reports are
saved to the daily_reports table for display in the console/web UI.

Privacy: When using the default Ollama provider, all data stays
on-premise. The Groq provider sends data to an external API and
should only be used for development/testing.
"""

import asyncio
import traceback
from collections import Counter
from datetime import date, datetime, time as dtime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from config import settings
from models import (
    SessionLocal, Employee, IdleTimePeriod, AppUsageLog, DailyReport, AppCategory,
)


# ============================================================
# Data Aggregation (query raw logs -> structured stats)
# ============================================================

def _aggregate_idle_time(db: Session, employee_id: str, report_date: date) -> dict:
    """Compute total idle minutes and count of idle periods for one day."""
    day_start = datetime.combine(report_date, dtime.min)
    day_end = datetime.combine(report_date + timedelta(days=1), dtime.min)

    periods = (
        db.query(IdleTimePeriod)
        .filter(
            IdleTimePeriod.employee_id == employee_id,
            IdleTimePeriod.started_at >= day_start,
            IdleTimePeriod.started_at < day_end,
        )
        .all()
    )

    total_idle_seconds: float = 0.0
    for p in periods:
        if p.duration_seconds is not None:
            total_idle_seconds += p.duration_seconds
        elif p.ended_at is not None:
            total_idle_seconds += (p.ended_at - p.started_at).total_seconds()
        else:
            # Still idle at report time — count from start to now
            total_idle_seconds += (datetime.utcnow() - p.started_at).total_seconds()

    return {
        "total_idle_minutes": round(total_idle_seconds / 60.0, 1),
        "idle_periods_count": len(periods),
    }


def _aggregate_app_usage(db: Session, employee_id: str, report_date: date) -> dict:
    """Compute categorized app usage minutes and top apps for one day."""
    day_start = datetime.combine(report_date, dtime.min)
    day_end = datetime.combine(report_date + timedelta(days=1), dtime.min)

    logs = (
        db.query(AppUsageLog)
        .filter(
            AppUsageLog.employee_id == employee_id,
            AppUsageLog.captured_at >= day_start,
            AppUsageLog.captured_at < day_end,
        )
        .all()
    )

    # Each log entry represents ~1 minute of usage (60s polling interval)
    category_minutes: Counter = Counter()
    app_minutes: Counter = Counter()

    for log in logs:
        category_minutes[log.category] += 1.0
        # Extract a short app name from the window title for top-apps
        short_name = log.window_title.split(" - ")[-1].strip() if " - " in log.window_title else log.window_title
        if len(short_name) > 50:
            short_name = short_name[:50] + "..."
        app_minutes[short_name] += 1.0

    top_apps = [
        {"app": app, "minutes": round(mins, 1), "category": "Unknown"}
        for app, mins in app_minutes.most_common(10)
    ]

    # Enrich top_apps with their categories
    for item in top_apps:
        for log in logs:
            short = log.window_title.split(" - ")[-1].strip() if " - " in log.window_title else log.window_title
            if short.startswith(item["app"][:20]):
                item["category"] = log.category
                break

    return {
        "productive_minutes": round(category_minutes.get("Productive", 0.0), 1),
        "unproductive_minutes": round(category_minutes.get("Unproductive", 0.0), 1),
        "neutral_minutes": round(category_minutes.get("Neutral", 0.0), 1),
        "communication_minutes": round(category_minutes.get("Communication", 0.0), 1),
        "uncategorized_minutes": round(category_minutes.get("Uncategorized", 0.0), 1),
        "total_tracked_minutes": round(sum(category_minutes.values()), 1),
        "top_apps": top_apps[:5],
    }


def aggregate_daily_stats(db: Session, employee_id: str, report_date: date) -> dict:
    """Full aggregation combining idle time and app usage for one employee-day."""
    idle_data = _aggregate_idle_time(db, employee_id, report_date)
    app_data = _aggregate_app_usage(db, employee_id, report_date)

    total_tracked = app_data["total_tracked_minutes"]
    total_idle = idle_data["total_idle_minutes"]
    total_active = max(total_tracked - total_idle, 0.0)

    productive = app_data["productive_minutes"]
    productivity_pct = round((productive / total_tracked * 100) if total_tracked > 0 else 0.0, 1)

    return {
        "employee_id": employee_id,
        "date": report_date,
        "total_tracked_minutes": total_tracked,
        "total_idle_minutes": total_idle,
        "total_active_minutes": round(total_active, 1),
        "productive_minutes": productive,
        "unproductive_minutes": app_data["unproductive_minutes"],
        "neutral_minutes": app_data["neutral_minutes"],
        "communication_minutes": app_data["communication_minutes"],
        "uncategorized_minutes": app_data["uncategorized_minutes"],
        "productivity_percentage": productivity_pct,
        "top_apps": app_data["top_apps"],
        "idle_periods_count": idle_data["idle_periods_count"],
    }


# ============================================================
# Prompt Formatting (stats -> human-readable text for the LLM)
# ============================================================

def _format_stats_for_llm(stats: dict, employee_display_name: str) -> str:
    """Converts aggregated stats into a clean text block the LLM can reason about."""
    top_apps_text = "\n".join(
        f"  - {app['app']}: {app['minutes']} min ({app['category']})"
        for app in stats["top_apps"]
    ) or "  - No application data recorded"

    return f"""Employee: {employee_display_name}
Date: {stats['date'].isoformat()}

=== Time Summary ===
Total Tracked Time: {stats['total_tracked_minutes']} minutes
Total Active Time:  {stats['total_active_minutes']} minutes
Total Idle Time:    {stats['total_idle_minutes']} minutes ({stats['idle_periods_count']} idle periods)

=== Category Breakdown ===
Productive:     {stats['productive_minutes']} minutes
Unproductive:   {stats['unproductive_minutes']} minutes
Communication:  {stats['communication_minutes']} minutes
Neutral:        {stats['neutral_minutes']} minutes
Uncategorized:  {stats['uncategorized_minutes']} minutes

=== Top Applications ===
{top_apps_text}

Productivity Percentage: {stats['productivity_percentage']}%
"""


# ============================================================
# LangChain LCEL Pipeline
# ============================================================

def _build_langchain_chain():
    """Constructs the LangChain LCEL chain based on the configured LLM provider.

    Returns the chain: prompt | llm | parser

    Uses ChatOllama (default, on-premise) or ChatGroq (cloud, for dev/testing).
    """
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_core.output_parsers import JsonOutputParser

    system_message = (
        "You are an enterprise productivity analyst AI. You analyze employee "
        "activity data and generate concise, professional productivity reports.\n\n"
        "Given the employee's daily activity data below, produce a JSON object "
        "with exactly two keys:\n"
        "1. \"summary\": A 2-3 sentence professional summary of the employee's "
        "productivity for the day. Mention specific applications and time "
        "breakdowns. Be factual and constructive, not judgmental.\n"
        "2. \"productivity_score\": An integer from 0 to 100 representing overall "
        "productivity (100 = maximally productive day, 0 = no productive work).\n\n"
        "Respond ONLY with valid JSON, no markdown, no explanation.\n\n"
        "Example output:\n"
        '{{"summary": "Employee spent 80% of their day in productive applications '
        'like VS Code and Terminal, with only 30 minutes of idle time across 2 '
        'breaks. High focus detected with minimal unproductive browsing.", '
        '"productivity_score": 85}}'
    )

    prompt = ChatPromptTemplate.from_messages([
        ("system", system_message),
        ("human", "Here is the employee's activity data for today:\n\n{activity_data}"),
    ])

    if settings.llm_provider == "groq" and settings.groq_api_key:
        from langchain_groq import ChatGroq
        llm = ChatGroq(
            model=settings.groq_model,
            api_key=settings.groq_api_key,
            temperature=0.3,
            max_tokens=300,
        )
    else:
        from langchain_ollama import ChatOllama
        llm = ChatOllama(
            model=settings.ollama_model,
            base_url=settings.ollama_base_url,
            temperature=0.3,
            format="json",
        )

    parser = JsonOutputParser()

    # LCEL chain: prompt -> llm -> parse JSON
    chain = prompt | llm | parser
    return chain


def _fallback_summary(stats: dict) -> dict:
    """Template-based fallback if the LLM is unreachable. Returns a
    deterministic summary from raw stats so reports always generate."""
    total = stats["total_tracked_minutes"]
    productive = stats["productive_minutes"]
    idle = stats["total_idle_minutes"]
    unproductive = stats["unproductive_minutes"]
    pct = stats["productivity_percentage"]

    top_app_names = ", ".join(a["app"] for a in stats["top_apps"][:3]) or "various applications"

    if pct >= 70:
        tone = "demonstrated strong focus"
        score = min(int(pct), 95)
    elif pct >= 40:
        tone = "had a moderately productive day"
        score = int(pct)
    else:
        tone = "had limited productive activity"
        score = max(int(pct), 10)

    summary = (
        f"Employee {tone} with {productive:.0f} minutes in productive applications "
        f"({pct:.0f}% of tracked time) including {top_app_names}. "
        f"Total idle time was {idle:.0f} minutes across {stats['idle_periods_count']} "
        f"break period(s), with {unproductive:.0f} minutes in unproductive applications."
    )

    return {"summary": summary, "productivity_score": score}


# ============================================================
# Report Generation (orchestrates aggregation + LLM)
# ============================================================

def generate_daily_report(
    employee_id: str,
    report_date: Optional[date] = None,
    force: bool = False,
) -> dict:
    """Generate an AI productivity report for one employee for one day.

    Args:
        employee_id: The employee's identifier.
        report_date: The date to report on (defaults to today).
        force: If True, regenerates even if a report already exists.

    Returns:
        The DailyReport record as a dict.
    """
    if report_date is None:
        report_date = date.today()

    db = SessionLocal()
    try:
        # Check for existing report
        existing = (
            db.query(DailyReport)
            .filter(
                DailyReport.employee_id == employee_id,
                DailyReport.report_date == report_date,
            )
            .first()
        )
        if existing and not force:
            return {
                "id": existing.id,
                "employee_id": existing.employee_id,
                "report_date": existing.report_date.isoformat(),
                "ai_summary": existing.ai_summary,
                "productivity_score": existing.productivity_score,
                "status": "already_exists",
            }

        # Get employee display name
        emp = db.query(Employee).filter(Employee.employee_id == employee_id).first()
        display_name = emp.display_name if emp else employee_id

        # Aggregate raw stats
        stats = aggregate_daily_stats(db, employee_id, report_date)

        # Skip report if no data at all
        if stats["total_tracked_minutes"] == 0 and stats["total_idle_minutes"] == 0:
            return {
                "employee_id": employee_id,
                "report_date": report_date.isoformat(),
                "status": "skipped_no_data",
                "ai_summary": "",
            }

        # Format data for LLM
        activity_text = _format_stats_for_llm(stats, display_name)

        # Try LLM chain
        ai_result: dict
        try:
            chain = _build_langchain_chain()
            ai_result = chain.invoke({"activity_data": activity_text})
            if not isinstance(ai_result, dict) or "summary" not in ai_result:
                raise ValueError(f"LLM returned unexpected format: {ai_result}")
        except Exception as e:
            print(f"[ai_summary] LLM call failed for {employee_id} on {report_date}: {e}")
            print(f"[ai_summary] Using template-based fallback")
            ai_result = _fallback_summary(stats)

        summary_text = str(ai_result.get("summary", ""))
        score = int(ai_result.get("productivity_score", 0))
        score = max(0, min(100, score))  # clamp to 0-100

        # Upsert report
        if existing and force:
            existing.total_active_minutes = stats["total_active_minutes"]
            existing.total_idle_minutes = stats["total_idle_minutes"]
            existing.productive_minutes = stats["productive_minutes"]
            existing.unproductive_minutes = stats["unproductive_minutes"]
            existing.neutral_minutes = stats["neutral_minutes"]
            existing.communication_minutes = stats["communication_minutes"]
            existing.top_apps = stats["top_apps"]
            existing.ai_summary = summary_text
            existing.productivity_score = score
            existing.generated_at = datetime.utcnow()
            db.commit()
            report = existing
        else:
            report = DailyReport(
                employee_id=employee_id,
                report_date=report_date,
                total_active_minutes=stats["total_active_minutes"],
                total_idle_minutes=stats["total_idle_minutes"],
                productive_minutes=stats["productive_minutes"],
                unproductive_minutes=stats["unproductive_minutes"],
                neutral_minutes=stats["neutral_minutes"],
                communication_minutes=stats["communication_minutes"],
                top_apps=stats["top_apps"],
                ai_summary=summary_text,
                productivity_score=score,
                generated_at=datetime.utcnow(),
            )
            db.add(report)
            db.commit()

        print(f"[ai_summary] Report generated for {employee_id} on {report_date}: score={score}")
        return {
            "id": report.id,
            "employee_id": report.employee_id,
            "report_date": report.report_date.isoformat(),
            "total_active_minutes": report.total_active_minutes,
            "total_idle_minutes": report.total_idle_minutes,
            "productive_minutes": report.productive_minutes,
            "unproductive_minutes": report.unproductive_minutes,
            "top_apps": report.top_apps,
            "ai_summary": report.ai_summary,
            "productivity_score": report.productivity_score,
            "generated_at": report.generated_at.isoformat(),
            "status": "generated",
        }

    except Exception as e:
        db.rollback()
        print(f"[ai_summary] Error generating report for {employee_id}: {e}")
        traceback.print_exc()
        return {
            "employee_id": employee_id,
            "report_date": report_date.isoformat() if report_date else None,
            "status": "error",
            "error": str(e),
        }
    finally:
        db.close()


# ============================================================
# Background Scheduler (runs inside FastAPI startup)
# ============================================================

async def daily_report_scheduler_loop():
    """Checks every 60 seconds if it's time to generate daily reports.
    Runs at the configured daily_report_hour:daily_report_minute in
    server-local time. Generates reports for all active employees
    who don't already have one for today.

    This is intentionally a simple polling loop rather than APScheduler
    to avoid adding a heavyweight dependency. The 60-second check
    window means reports fire within 1 minute of the target time."""
    target_hour = settings.daily_report_hour
    target_minute = settings.daily_report_minute
    last_run_date: Optional[date] = None

    print(f"[ai_summary] Scheduler started. Daily reports at {target_hour:02d}:{target_minute:02d} server-local time")

    while True:
        try:
            now = datetime.now()
            today = now.date()

            # Fire if we're in the target minute window and haven't run today
            if (
                now.hour == target_hour
                and now.minute == target_minute
                and last_run_date != today
            ):
                print(f"[ai_summary] Triggering daily report generation for {today}")
                last_run_date = today

                db = SessionLocal()
                try:
                    employees = (
                        db.query(Employee)
                        .filter(Employee.active == True)  # noqa: E712
                        .all()
                    )
                finally:
                    db.close()

                for emp in employees:
                    try:
                        result = generate_daily_report(emp.employee_id, today)
                        print(f"[ai_summary]   {emp.employee_id}: {result.get('status', 'unknown')}")
                    except Exception as e:
                        print(f"[ai_summary]   {emp.employee_id}: error - {e}")

                print(f"[ai_summary] Daily report generation complete for {len(employees)} employees")

        except Exception as e:
            print(f"[ai_summary] Scheduler error: {e}")

        await asyncio.sleep(60)


# ============================================================
# Q&A Interactive Intelligence Assistant (Step 1)
# ============================================================

def ask_employee_activity_llm(employee_id: str, question: str, target_date: Optional[date] = None) -> str:
    """
    Queries AppUsageLog and IdleTimePeriod records for an employee for the target day,
    formats them into structured context, and runs a LangChain LCEL chain with ChatOllama/ChatGroq.
    Includes an automatic heuristic fallback if the LLM backend is offline.
    """
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_core.output_parsers import StrOutputParser

    if target_date is None:
        target_date = date.today()

    day_start = datetime.combine(target_date, dtime.min)
    day_end = datetime.combine(target_date + timedelta(days=1), dtime.min)

    db = SessionLocal()
    try:
        emp = db.query(Employee).filter(Employee.employee_id == employee_id).first()
        display_name = emp.display_name if emp else employee_id

        app_logs = (
            db.query(AppUsageLog)
            .filter(
                AppUsageLog.employee_id == employee_id,
                AppUsageLog.captured_at >= day_start,
                AppUsageLog.captured_at < day_end,
            )
            .order_by(AppUsageLog.captured_at.asc())
            .all()
        )

        idle_periods = (
            db.query(IdleTimePeriod)
            .filter(
                IdleTimePeriod.employee_id == employee_id,
                IdleTimePeriod.started_at >= day_start,
                IdleTimePeriod.started_at < day_end,
            )
            .order_by(IdleTimePeriod.started_at.asc())
            .all()
        )

        app_usage_lines = [
            f"[{log.captured_at.strftime('%H:%M:%S')}] Category: {log.category} | App: {log.window_title}"
            for log in app_logs
        ]
        app_usage_text = "\n".join(app_usage_lines) if app_usage_lines else "No application usage recorded for this date."

        idle_lines = []
        for p in idle_periods:
            start_str = p.started_at.strftime('%H:%M:%S')
            end_str = p.ended_at.strftime('%H:%M:%S') if p.ended_at else "Ongoing"
            dur = f"{round(p.duration_seconds / 60, 1)} mins" if p.duration_seconds is not None else "In progress"
            idle_lines.append(f"Idle from {start_str} to {end_str} (Duration: {dur})")
        idle_text = "\n".join(idle_lines) if idle_lines else "No idle/inactivity periods recorded for this date."

        context = (
            f"Employee: {display_name} (ID: {employee_id})\n"
            f"Date: {target_date.isoformat()}\n\n"
            f"=== Idle Inactivity Periods (>= 5 minutes) ===\n"
            f"{idle_text}\n\n"
            f"=== Chronological Application & Window Logs ===\n"
            f"{app_usage_text}"
        )

        prompt = ChatPromptTemplate.from_messages([
            (
                "system",
                "You are an enterprise AI workplace intelligence analyst for the CyberSentinel Monitoring System. "
                "Answer the user's question accurately, concisely, and factually based ONLY on the provided employee activity context. "
                "Do not invent facts. If the information is not in the logs, state that clearly."
            ),
            (
                "human",
                "Employee Activity Context:\n"
                "----------------------------------------\n"
                "{context}\n"
                "----------------------------------------\n"
                "Question: {question}"
            ),
        ])

        if settings.llm_provider == "groq" and settings.groq_api_key:
            from langchain_groq import ChatGroq
            llm = ChatGroq(
                model=settings.groq_model,
                api_key=settings.groq_api_key,
                temperature=0.2,
                max_tokens=350,
            )
        else:
            from langchain_ollama import ChatOllama
            llm = ChatOllama(
                model=settings.ollama_model,
                base_url=settings.ollama_base_url,
                temperature=0.2,
            )

        chain = prompt | llm | StrOutputParser()

        try:
            return chain.invoke({"context": context, "question": question})
        except Exception as llm_err:
            print(f"[ai_chat] LLM call failed: {llm_err}. Generating fallback answer from telemetry...")
            # Fallback answer if Ollama is offline
            total_apps = len(app_logs)
            unique_apps = list(set([log.window_title for log in app_logs]))[:5]
            apps_summary = ", ".join(unique_apps) if unique_apps else "None"
            return (
                f"[Ollama Offline Fallback] For {display_name} on {target_date.isoformat()}: "
                f"There are {total_apps} application logs and {len(idle_periods)} idle periods recorded. "
                f"Active apps detected include: {apps_summary}. "
                f"(Start Ollama to receive generative reasoning)."
            )

    finally:
        db.close()

