"""
modules/exporter.py  -  Executive PDF Report Generator
================================================
Generates clean, professional business reports from chat histories
by stripping out technical SQL queries and presenting only insights.
"""
import re
from pathlib import Path
from datetime import datetime
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, HRFlowable
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors

REPORTS_DIR = Path("exported_reports")


def clean_for_executive_pdf(text):
    """Strips out technical SQL code blocks, leaving only business insights."""
    cleaned = re.sub(r"```(?:sql)?[\s\S]*?```", "", text, flags=re.I)
    return cleaned.strip()


def generate_pdf_report(messages, filename="Executive_Summary_Report.pdf"):
    """
    Generates a clean, professional PDF document from chat history,
    excluding technical queries and focusing entirely on business solutions.
    """
    REPORTS_DIR.mkdir(exist_ok=True)
    filepath = REPORTS_DIR / filename

    doc = SimpleDocTemplate(
        str(filepath),
        pagesize=letter,
        rightMargin=54,
        leftMargin=54,
        topMargin=54,
        bottomMargin=54,
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "ExecTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=4,
    )

    subtitle_style = ParagraphStyle(
        "ExecSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#64748B"),
        spaceAfter=18,
    )

    q_style = ParagraphStyle(
        "ExecQuestion",
        parent=styles["Heading3"],
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=15,
        textColor=colors.HexColor("#1E293B"),
        spaceBefore=12,
        spaceAfter=6,
    )

    a_style = ParagraphStyle(
        "ExecAnswer",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=15,
        textColor=colors.HexColor("#334155"),
        spaceAfter=12,
    )

    story = []

    story.append(Paragraph("Executive Business Intelligence Report", title_style))
    story.append(Paragraph(f"Generated on {datetime.now().strftime('%B %d, %Y at %H:%M')}", subtitle_style))
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#CBD5E1"), spaceAfter=15))

    has_content = False
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content", "")

        if role == "user":
            story.append(Paragraph(f"<b>Query:</b> {content}", q_style))
            has_content = True
        elif role == "assistant":
            professional_answer = clean_for_executive_pdf(content)
            if professional_answer:
                story.append(
                    Paragraph(f"<b>Insight & Solution:</b><br/>{professional_answer.replace(chr(10), '<br/>')}", a_style)
                )
                story.append(Spacer(1, 8))
                has_content = True

    if not has_content:
        story.append(Paragraph("No report insights recorded yet.", a_style))

    doc.build(story)
    return str(filepath)