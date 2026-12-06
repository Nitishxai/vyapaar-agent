import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.mcp_server.billing.invoice_schemas import InvoiceRecord

SIMULATION_DISCLAIMER = "SIMULATED — NO REAL MONEY TRANSFERRED"
NON_TAX_DISCLAIMER = "DEMO / BUSINESS RECORD — NOT A TAX OR GST-COMPLIANT INVOICE"


def format_inr_from_paise(paise: int) -> str:
    if paise < 0:
        raise ValueError("paise must be non-negative")
    rupees, remainder = divmod(paise, 100)
    return f"INR {rupees:,}.{remainder:02d}"


def render_invoice_pdf(record: InvoiceRecord) -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Invoice {record.invoice_number}",
        author=record.shop_name,
    )

    styles = getSampleStyleSheet()
    banner_style = ParagraphStyle(
        "BannerStyle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=9.5,
        leading=13,
        textColor=colors.HexColor("#7C2D12"),
        alignment=1,
    )
    title_style = ParagraphStyle(
        "TitleStyle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "SubtitleStyle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=13,
        textColor=colors.HexColor("#475569"),
    )
    label_style = ParagraphStyle(
        "LabelStyle",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#334155"),
    )
    cell_style = ParagraphStyle(
        "CellStyle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#0F172A"),
    )

    elements: list[object] = []

    banner_table = Table(
        [
            [Paragraph(escape(SIMULATION_DISCLAIMER), banner_style)],
            [Paragraph(escape(NON_TAX_DISCLAIMER), banner_style)],
        ],
        colWidths=[174 * mm],
    )
    banner_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FFF7ED")),
                ("BOX", (0, 0), (-1, -1), 1.0, colors.HexColor("#EA580C")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(banner_table)
    elements.append(Spacer(1, 8 * mm))

    elements.append(Paragraph(escape(record.shop_name), title_style))
    elements.append(Paragraph(escape(record.shop_details), subtitle_style))
    elements.append(Spacer(1, 6 * mm))

    meta_table = Table(
        [
            [
                Paragraph("<b>Invoice Number:</b>", label_style),
                Paragraph(escape(record.invoice_number), cell_style),
                Paragraph("<b>Order Reference:</b>", label_style),
                Paragraph(escape(f"#{record.order_id}"), cell_style),
            ],
            [
                Paragraph("<b>Invoice Date:</b>", label_style),
                Paragraph(escape(record.created_at), cell_style),
                Paragraph("<b>Payment Status:</b>", label_style),
                Paragraph(escape(record.payment_status), cell_style),
            ],
            [
                Paragraph("<b>Customer:</b>", label_style),
                Paragraph(escape(record.customer_name), cell_style),
                Paragraph("<b>Payment Reference:</b>", label_style),
                Paragraph(escape(record.payment_reference), cell_style),
            ],
            [
                Paragraph("<b>Customer Details:</b>", label_style),
                Paragraph(escape(record.customer_details), cell_style),
                Paragraph("<b>Currency:</b>", label_style),
                Paragraph("INR (Indian Rupee)", cell_style),
            ],
        ],
        colWidths=[31 * mm, 47 * mm, 33 * mm, 63 * mm],
    )
    meta_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#CBD5E1")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2E8F0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(meta_table)
    elements.append(Spacer(1, 7 * mm))

    item_rows: list[list[object]] = [
        [
            Paragraph("<b>Product</b>", label_style),
            Paragraph("<b>Unit</b>", label_style),
            Paragraph("<b>Qty</b>", label_style),
            Paragraph("<b>Unit Price</b>", label_style),
            Paragraph("<b>Line Total</b>", label_style),
        ]
    ]
    for item in record.items:
        item_rows.append(
            [
                Paragraph(escape(item.product_name), cell_style),
                Paragraph(escape(item.unit or "-"), cell_style),
                Paragraph(str(item.quantity), cell_style),
                Paragraph(format_inr_from_paise(item.unit_price_paise), cell_style),
                Paragraph(format_inr_from_paise(item.line_total_paise), cell_style),
            ]
        )

    items_table = Table(
        item_rows,
        colWidths=[68 * mm, 22 * mm, 18 * mm, 33 * mm, 33 * mm],
        repeatRows=1,
    )
    items_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E2E8F0")),
                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#94A3B8")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(items_table)
    elements.append(Spacer(1, 6 * mm))

    totals_table = Table(
        [
            ["Subtotal", format_inr_from_paise(record.subtotal_paise)],
            [
                "Tax (Non-tax demo record)",
                format_inr_from_paise(record.tax_paise),
            ],
            ["Final Order Total (INR)", format_inr_from_paise(record.total_paise)],
        ],
        colWidths=[124 * mm, 50 * mm],
    )
    totals_table.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
                ("FONTNAME", (0, 0), (-1, 1), "Helvetica"),
                ("FONTNAME", (0, 2), (-1, 2), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("BACKGROUND", (0, 2), (-1, 2), colors.HexColor("#F1F5F9")),
                ("BOX", (0, 0), (-1, -1), 0.75, colors.HexColor("#94A3B8")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(totals_table)
    elements.append(Spacer(1, 10 * mm))

    elements.append(Paragraph(escape(SIMULATION_DISCLAIMER), banner_style))
    elements.append(Spacer(1, 2 * mm))
    elements.append(Paragraph(escape(NON_TAX_DISCLAIMER), subtitle_style))

    document.build(elements)
    return buffer.getvalue()
