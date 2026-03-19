#!/usr/bin/env python3
"""Solar panel quote PDF generator for the Danish market."""

import argparse
import re
from datetime import date
from pathlib import Path

import yaml
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm, mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.graphics.shapes import Drawing, Rect, String


CONFIG_PATH = Path(__file__).parent / "config.yaml"


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def prompt_input(label, default=None, cast=str, choices=None):
    """Interactive prompt with optional default, type cast, and choices."""
    suffix = ""
    if choices:
        suffix = f" [{'/'.join(choices)}]"
    if default is not None:
        suffix += f" (standard: {default})"
    while True:
        raw = input(f"{label}{suffix}: ").strip()
        if not raw and default is not None:
            return cast(default)
        if not raw:
            print("  Venligst indtast en værdi.")
            continue
        if choices and raw.upper() not in [c.upper() for c in choices]:
            print(f"  Vælg en af: {', '.join(choices)}")
            continue
        try:
            return cast(raw)
        except (ValueError, TypeError):
            print(f"  Ugyldig værdi. Forventet type: {cast.__name__}")


def gather_inputs(cfg):
    """Collect all inputs interactively."""
    print("\n=== Solcelle Tilbuds-Generator ===\n")

    customer_name = prompt_input("Kundenavn")
    customer_address = prompt_input("Kundeadresse")

    input_mode = prompt_input(
        "Indtast tagflade i m² eller antal paneler?",
        choices=["m2", "antal"],
        default="m2",
        cast=str,
    ).lower()

    panel_area = cfg["panel"]["area_m2"]
    if input_mode == "m2":
        roof_m2 = prompt_input("Tagflade (m²)", cast=float)
        panel_count = int(roof_m2 / panel_area)
    else:
        panel_count = prompt_input("Antal paneler", cast=int)
        roof_m2 = panel_count * panel_area

    orientations = list(cfg["production"]["orientation_factors"].keys())
    orientation = prompt_input(
        "Tagorientering", choices=orientations, default="S", cast=str
    ).upper()

    annual_consumption = prompt_input(
        "Årligt elforbrug (kWh)", default=4000, cast=float
    )

    battery = prompt_input("Batteri? (ja/nej)", default="nej", cast=str).lower()
    battery_kwh = 0.0
    if battery in ("ja", "j", "yes", "y"):
        battery_kwh = prompt_input("Batterikapacitet (kWh)", default=10, cast=float)

    company_name = prompt_input("Firmanavn", default=cfg["company"]["name"], cast=str)

    return {
        "customer_name": customer_name,
        "customer_address": customer_address,
        "roof_m2": roof_m2,
        "panel_count": panel_count,
        "orientation": orientation,
        "annual_consumption": annual_consumption,
        "battery_kwh": battery_kwh,
        "company_name": company_name,
    }


def calculate(inputs, cfg):
    """Run all financial and production calculations."""
    panel_count = inputs["panel_count"]
    watt_peak = cfg["panel"]["watt_peak"]
    system_kwp = panel_count * watt_peak / 1000

    orientation_factor = cfg["production"]["orientation_factors"].get(
        inputs["orientation"], 1.0
    )
    kwh_per_kwp = cfg["production"]["kwh_per_kwp"]
    annual_production = system_kwp * orientation_factor * kwh_per_kwp

    # Self-consumption ratio
    sc = cfg["self_consumption"]
    if inputs["battery_kwh"] > 0:
        self_consumption_ratio = min(
            sc["without_battery"] + sc["with_battery_per_kwh"] * inputs["battery_kwh"],
            sc["max_with_battery"],
        )
    else:
        self_consumption_ratio = sc["without_battery"]

    el_price = cfg["prices"]["electricity_kwh"]
    spot_price = cfg["prices"]["spot_surplus_kwh"]

    self_consumed = annual_production * self_consumption_ratio
    surplus = annual_production * (1 - self_consumption_ratio)
    annual_savings = self_consumed * el_price + surplus * spot_price

    # Costs
    system_cost = system_kwp * cfg["costs"]["per_kwp"]
    battery_cost = inputs["battery_kwh"] * cfg["costs"]["battery_per_kwh"]
    total_cost = system_cost + battery_cost

    payback_years = total_cost / annual_savings if annual_savings > 0 else float("inf")

    # 25-year savings with degradation and price increases
    fin = cfg["financial"]
    lifetime = fin["system_lifetime_years"]
    degradation = fin["annual_degradation"]
    price_increase = fin["annual_price_increase"]

    yearly_savings = []
    cumulative = 0.0
    for year in range(1, lifetime + 1):
        year_production = annual_production * (1 - degradation) ** year
        year_el_price = el_price * (1 + price_increase) ** year
        year_spot = spot_price * (1 + price_increase) ** year
        year_self = year_production * self_consumption_ratio
        year_surplus = year_production * (1 - self_consumption_ratio)
        year_saving = year_self * year_el_price + year_surplus * year_spot
        cumulative += year_saving
        yearly_savings.append(
            {"year": year, "saving": year_saving, "cumulative": cumulative}
        )

    total_25y_savings = cumulative
    net_25y_savings = total_25y_savings - total_cost

    return {
        "panel_count": panel_count,
        "system_kwp": system_kwp,
        "orientation_factor": orientation_factor,
        "annual_production": annual_production,
        "self_consumption_ratio": self_consumption_ratio,
        "self_consumed": self_consumed,
        "surplus": surplus,
        "annual_savings": annual_savings,
        "system_cost": system_cost,
        "battery_cost": battery_cost,
        "total_cost": total_cost,
        "payback_years": payback_years,
        "total_25y_savings": total_25y_savings,
        "net_25y_savings": net_25y_savings,
        "yearly_savings": yearly_savings,
        "lifetime": cfg["financial"]["system_lifetime_years"],
    }


def fmt_dkk(amount):
    """Format number as Danish kroner."""
    return f"{amount:,.0f} DKK".replace(",", ".")


def fmt_kwh(amount):
    """Format number as kWh."""
    return f"{amount:,.0f} kWh".replace(",", ".")


def build_savings_chart(yearly_savings, total_cost):
    """Create a bar chart showing cumulative savings vs cost over 25 years."""
    width = 480
    height = 220
    drawing = Drawing(width, height)

    chart_left = 55
    chart_bottom = 30
    chart_width = width - chart_left - 20
    chart_height = height - 50

    max_val = max(s["cumulative"] for s in yearly_savings)
    max_val = max(max_val, total_cost) * 1.1

    # Y-axis labels
    for i in range(5):
        y_val = max_val * i / 4
        y_pos = chart_bottom + chart_height * i / 4
        label = f"{y_val / 1000:.0f}k"
        drawing.add(
            String(chart_left - 5, y_pos - 3, label, fontSize=7, textAnchor="end")
        )

    # Cost reference line
    cost_y = chart_bottom + (total_cost / max_val) * chart_height
    drawing.add(
        Rect(
            chart_left,
            cost_y,
            chart_width,
            0.5,
            fillColor=colors.HexColor("#e74c3c"),
            strokeColor=None,
        )
    )
    drawing.add(
        String(
            chart_left + chart_width + 2,
            cost_y - 3,
            "Investering",
            fontSize=6,
            fillColor=colors.HexColor("#e74c3c"),
        )
    )

    # Bars
    n_bars = len(yearly_savings)
    bar_width = chart_width / n_bars * 0.8
    gap = chart_width / n_bars * 0.2

    for i, s in enumerate(yearly_savings):
        x = chart_left + i * (bar_width + gap)
        bar_height = (s["cumulative"] / max_val) * chart_height

        color = (
            colors.HexColor("#27ae60")
            if s["cumulative"] >= total_cost
            else colors.HexColor("#3498db")
        )
        drawing.add(
            Rect(
                x,
                chart_bottom,
                bar_width,
                bar_height,
                fillColor=color,
                strokeColor=None,
            )
        )

        # X-axis label every 5 years
        if s["year"] % 5 == 0 or s["year"] == 1:
            drawing.add(
                String(
                    x + bar_width / 2,
                    chart_bottom - 12,
                    str(s["year"]),
                    fontSize=7,
                    textAnchor="middle",
                )
            )

    # Title
    drawing.add(
        String(
            width / 2,
            height - 10,
            "Kumulativ besparelse over 25 år (DKK)",
            fontSize=9,
            textAnchor="middle",
            fontName="Helvetica-Bold",
        )
    )

    # Legend
    drawing.add(
        Rect(
            chart_left,
            height - 25,
            8,
            8,
            fillColor=colors.HexColor("#3498db"),
            strokeColor=None,
        )
    )
    drawing.add(String(chart_left + 12, height - 24, "Før tilbagebetaling", fontSize=7))
    drawing.add(
        Rect(
            chart_left + 110,
            height - 25,
            8,
            8,
            fillColor=colors.HexColor("#27ae60"),
            strokeColor=None,
        )
    )
    drawing.add(
        String(chart_left + 122, height - 24, "Efter tilbagebetaling", fontSize=7)
    )

    return drawing


def generate_pdf(inputs, calc, cfg, output_path):
    """Generate the quote PDF."""
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        topMargin=1.5 * cm,
        bottomMargin=2 * cm,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
    )

    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "TilbudTitle",
        parent=styles["Heading1"],
        fontSize=20,
        spaceAfter=6,
        textColor=colors.HexColor("#2c3e50"),
    )

    heading_style = ParagraphStyle(
        "TilbudHeading",
        parent=styles["Heading2"],
        fontSize=13,
        spaceBefore=14,
        spaceAfter=6,
        textColor=colors.HexColor("#2c3e50"),
    )

    normal_style = ParagraphStyle(
        "TilbudNormal",
        parent=styles["Normal"],
        fontSize=10,
        leading=14,
    )

    small_style = ParagraphStyle(
        "TilbudSmall",
        parent=styles["Normal"],
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#7f8c8d"),
    )

    elements = []

    # --- Header ---
    today = date.today().strftime("%d-%m-%Y")
    company = cfg["company"]

    header_data = [
        [
            Paragraph(f"<b>{inputs['company_name']}</b>", normal_style),
            Paragraph(f"<b>Tilbud</b><br/>Dato: {today}", normal_style),
        ],
        [
            Paragraph(
                f"{company['address']}<br/>"
                f"Tlf: {company['phone']}<br/>"
                f"Email: {company['email']}<br/>"
                f"CVR: {company['cvr']}",
                small_style,
            ),
            "",
        ],
    ]
    header_table = Table(header_data, colWidths=[9 * cm, 8 * cm])
    header_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
            ]
        )
    )
    elements.append(header_table)
    elements.append(Spacer(1, 8 * mm))

    # --- Title ---
    elements.append(Paragraph("Tilbud på solcelleanlæg", title_style))
    elements.append(Spacer(1, 4 * mm))

    # --- Customer info ---
    elements.append(Paragraph("Kundeoplysninger", heading_style))
    customer_data = [
        ["Navn:", inputs["customer_name"]],
        ["Adresse:", inputs["customer_address"]],
        ["Årligt elforbrug:", fmt_kwh(inputs["annual_consumption"])],
    ]
    customer_table = Table(customer_data, colWidths=[4 * cm, 13 * cm])
    customer_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    elements.append(customer_table)

    # --- System specification ---
    elements.append(Paragraph("Systemspecifikation", heading_style))
    spec_data = [
        ["Komponent", "Specifikation"],
        ["Antal paneler", f"{calc['panel_count']} stk."],
        ["Paneleffekt", f"{cfg['panel']['watt_peak']} Wp"],
        ["Samlet systemstørrelse", f"{calc['system_kwp']:.1f} kWp"],
        ["Tagorientering", inputs["orientation"]],
        ["Orienteringsfaktor", f"{calc['orientation_factor']:.0%}"],
    ]
    if inputs["battery_kwh"] > 0:
        spec_data.append(["Batteri", f"{inputs['battery_kwh']:.0f} kWh"])

    spec_table = Table(spec_data, colWidths=[8.5 * cm, 8.5 * cm])
    spec_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2c3e50")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#bdc3c7")),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.white, colors.HexColor("#f8f9fa")],
                ),
            ]
        )
    )
    elements.append(spec_table)

    # --- Production estimate ---
    elements.append(Paragraph("Produktionsestimat", heading_style))
    prod_data = [
        ["Parameter", "Værdi"],
        ["Årlig produktion", fmt_kwh(calc["annual_production"])],
        [
            "Egetforbrug",
            f"{calc['self_consumption_ratio']:.0%} ({fmt_kwh(calc['self_consumed'])})",
        ],
        ["Overskudsstrøm til net", fmt_kwh(calc["surplus"])],
    ]
    prod_table = Table(prod_data, colWidths=[8.5 * cm, 8.5 * cm])
    prod_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2c3e50")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#bdc3c7")),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.white, colors.HexColor("#f8f9fa")],
                ),
            ]
        )
    )
    elements.append(prod_table)

    # --- Financial overview ---
    elements.append(Paragraph("Økonomisk overblik", heading_style))
    fin_data = [
        ["Post", "Beløb"],
        ["Solcelleanlæg", fmt_dkk(calc["system_cost"])],
    ]
    if inputs["battery_kwh"] > 0:
        fin_data.append(["Batteri", fmt_dkk(calc["battery_cost"])])
    fin_data.extend(
        [
            ["Samlet investering", fmt_dkk(calc["total_cost"])],
            ["Årlig besparelse (år 1)", fmt_dkk(calc["annual_savings"])],
            ["Tilbagebetalingstid", f"{calc['payback_years']:.1f} år"],
            [
                f"Samlet besparelse ({calc['lifetime']} år)",
                fmt_dkk(calc["total_25y_savings"]),
            ],
            [f"Nettogevinst ({calc['lifetime']} år)", fmt_dkk(calc["net_25y_savings"])],
        ]
    )
    fin_table = Table(fin_data, colWidths=[8.5 * cm, 8.5 * cm])

    # Highlight total row
    total_row = 3 if inputs["battery_kwh"] > 0 else 2
    fin_style_commands = [
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2c3e50")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#bdc3c7")),
        (
            "ROWBACKGROUNDS",
            (0, 1),
            (-1, -1),
            [colors.white, colors.HexColor("#f8f9fa")],
        ),
        ("FONTNAME", (0, total_row), (-1, total_row), "Helvetica-Bold"),
        ("BACKGROUND", (0, total_row), (-1, total_row), colors.HexColor("#ecf0f1")),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("TEXTCOLOR", (0, -1), (-1, -1), colors.HexColor("#27ae60")),
    ]
    fin_table.setStyle(TableStyle(fin_style_commands))
    elements.append(fin_table)

    # --- Savings chart ---
    elements.append(Spacer(1, 6 * mm))
    chart = build_savings_chart(calc["yearly_savings"], calc["total_cost"])
    elements.append(chart)

    # --- Terms ---
    elements.append(Spacer(1, 8 * mm))
    elements.append(Paragraph("Vilkår og betingelser", heading_style))
    terms_text = cfg.get("terms", "").replace("\n", "<br/>")
    elements.append(Paragraph(terms_text, small_style))

    doc.build(elements)
    return output_path


def sanitize_filename(name):
    """Make a string safe for use in filenames."""
    return re.sub(r"[^\w\s-]", "", name).strip().replace(" ", "_").lower()


def main():
    parser = argparse.ArgumentParser(description="Solcelle Tilbuds-Generator")
    parser.add_argument(
        "-c",
        "--config",
        type=str,
        default=str(CONFIG_PATH),
        help="Path to config YAML file",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        type=str,
        default=".",
        help="Directory for output PDF",
    )
    args = parser.parse_args()

    cfg = load_config()

    inputs = gather_inputs(cfg)
    calc = calculate(inputs, cfg)

    # Build filename
    customer_slug = sanitize_filename(inputs["customer_name"])
    today_str = date.today().strftime("%Y-%m-%d")
    filename = f"tilbud_{customer_slug}_{today_str}.pdf"
    output_path = Path(args.output_dir) / filename

    generate_pdf(inputs, calc, cfg, output_path)

    # Summary
    print(f"\n{'=' * 50}")
    print(f"Tilbud genereret: {output_path}")
    print(f"{'=' * 50}")
    print(f"System: {calc['panel_count']} paneler, {calc['system_kwp']:.1f} kWp")
    print(f"Årlig produktion: {calc['annual_production']:,.0f} kWh")
    print(f"Investering: {fmt_dkk(calc['total_cost'])}")
    print(f"Årlig besparelse: {fmt_dkk(calc['annual_savings'])}")
    print(f"Tilbagebetaling: {calc['payback_years']:.1f} år")
    print(f"25-års nettogevinst: {fmt_dkk(calc['net_25y_savings'])}")


if __name__ == "__main__":
    main()
