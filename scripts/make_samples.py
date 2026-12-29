"""Create the made-up sample files in sample_data/. Every name and number is fictional."""

import sys
from pathlib import Path

import pandas as pd
import pymupdf

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "sample_data"

PAGES = [
    ("Bluepeak Outdoors: Employee Handbook 2026", [
        "Bluepeak Outdoors is a fictional company that designs tents, backpacks and camp stoves. It was founded in 2011 by Mara Lindqvist and Tomas Reyes in a rented garage in Pune. The company now has 184 employees across three offices: Pune (head office), Porto and Calgary.",
        "This handbook explains how we work, what we offer and what we expect. It applies to all full-time and part-time employees from 1 January 2026. Contractors should follow the terms in their own agreements.",
        "Our three values are: build it to last, tell the truth early, and leave the trail better than you found it. Managers are asked to use these values in hiring, feedback and yearly reviews.",
        "Questions about this handbook go to the People team at people@bluepeak.example. The handbook is reviewed every November, and changes are announced at the December all-hands meeting.",
    ]),
    ("Leave and time off", [
        "Full-time employees receive 24 days of paid annual leave each calendar year. Part-time employees receive a share of this based on their contracted hours. Public holidays are given in addition to annual leave.",
        "Up to 6 unused days can be carried over to the next year. Carried-over days must be used by 31 March, after which they expire. Unused leave is not paid out, except when an employee leaves the company.",
        "Leave requests of three days or more must be submitted in the Trailhead portal at least 14 days in advance. Shorter requests need two working days of notice. Managers should reply within two working days.",
        "Employees receive 12 days of paid sick leave a year. A medical certificate is needed only when an absence lasts more than three working days in a row. Tell your manager before 10:00 on the first day you are unwell.",
        "Parental leave is 26 weeks at full pay for the primary caregiver and 8 weeks at full pay for the secondary caregiver. Both apply to birth and adoption. Employees qualify after nine months of service.",
        "After five years of service, employees may take a four-week sabbatical at full pay. It must be agreed with the department head at least four months before it starts, and it cannot be combined with parental leave.",
        "Every employee also receives two volunteering days a year to work with a registered charity. These days do not carry over.",
    ]),
    ("Travel and expenses", [
        "Business travel must be approved by your manager before you book. Trips that cost more than $2,500 in total also need approval from the finance director, Ines Carvalho.",
        "The daily meal allowance is $55 for domestic trips and $80 for international trips. Alcohol is not covered. Hotels should cost no more than $160 a night, or $220 a night in cities on the high-cost list in Trailhead.",
        "Economy class is the standard for all flights. Premium economy is allowed for flights longer than eight hours. Business class is not reimbursed under any circumstances.",
        "Submit expense claims within 30 days of the end of the trip, with a receipt for every item above $20. Approved claims are paid with the next monthly salary. Claims submitted after 60 days are rejected.",
        "Employees who drive their own car for work are paid $0.45 for each kilometre. Parking and tolls are paid in addition, but fines are not.",
    ]),
    ("Remote work and equipment", [
        "Bluepeak uses a hybrid model. Employees work from an office at least two days a week, and Wednesday is the shared office day for every team. Core hours are 10:00 to 15:00 local time.",
        "Employees may work from another country for up to 20 working days a year. This needs approval from the People team at least 30 days before travel, because of tax and visa rules.",
        "New employees receive a laptop, a monitor and a one-time home office budget of $400. Laptops are replaced every four years. Equipment must be returned within 10 days of the last working day.",
        "Every laptop must use full-disk encryption and a password manager. Two-factor authentication is required for email, Trailhead and the code repository. Never share passwords, including with the IT team.",
        "Report a lost or stolen device to security@bluepeak.example within four hours of noticing. The security team can lock and erase the device remotely. Nobody is punished for reporting an honest mistake.",
    ]),
    ("Product warranty and returns", [
        "This page is a summary for employees who speak with customers. The Ridgeline tent has a five-year warranty, the Switchback backpack has a ten-year warranty, and the Ember camp stove has a two-year warranty.",
        "The warranty covers faults in materials and workmanship. It does not cover normal wear, accidents, or damage from the wrong fuel. The Ember stove must be used only with isobutane-propane canisters.",
        "Customers can return unused products within 45 days for a full refund. Used products can be exchanged within 45 days if they are faulty. Return shipping is free in the countries where we have an office.",
        "Repairs are handled by the Porto workshop, led by Duarte Nunes. A typical repair takes 12 working days. Customers pay a flat fee of $35 for repairs that the warranty does not cover.",
        "In March 2025 Bluepeak recalled 1,320 Ember stoves from batch E-417 because of a faulty valve seal. Any customer who still has a stove from this batch should stop using it and will receive a free replacement.",
    ]),
]


def make_pdf(path: Path) -> None:
    doc = pymupdf.open()
    for number, (title, paragraphs) in enumerate(PAGES, start=1):
        page = doc.new_page()
        body = "".join(f"<p>{p}</p>" for p in paragraphs)
        html = f"<h2>{title}</h2>{body}<p><i>Page {number}. Fictional sample document.</i></p>"
        spare, _ = page.insert_htmlbox(
            pymupdf.Rect(60, 55, 535, 790), html, css="* {font-family: sans-serif; font-size: 11px;} h2 {font-size: 18px;}"
        )
        if spare < 0:
            raise ValueError(f"Page {number} does not fit")
    doc.set_metadata({"title": PAGES[0][0], "author": "DocuSeek sample data"})
    doc.subset_fonts()
    doc.save(path, garbage=4, deflate=True)


def make_tables(csv_path: Path, xlsx_path: Path) -> None:
    products = {"Ridgeline tent": 289, "Switchback backpack": 149, "Ember stove": 65}
    regions = ["India", "Europe", "Canada"]
    rows = []
    for month in range(1, 13):
        for p, (product, price) in enumerate(products.items()):
            for r, region in enumerate(regions):
                units = 40 + (month * 7 + p * 23 + r * 11) % 60
                rows.append({"month": f"2025-{month:02d}", "region": region, "product": product,
                             "units_sold": units, "unit_price": price, "revenue": units * price})
    pd.DataFrame(rows).to_csv(csv_path, index=False)

    employees = pd.DataFrame(
        [("Asha Kulkarni", "Design", "Pune", 2016, 71000), ("Duarte Nunes", "Repairs", "Porto", 2014, 58000),
         ("Ines Carvalho", "Finance", "Porto", 2013, 96000), ("Liam Fraser", "Sales", "Calgary", 2019, 63000),
         ("Meera Joshi", "Engineering", "Pune", 2018, 84000), ("Noah Tremblay", "Sales", "Calgary", 2022, 54000),
         ("Rohan Desai", "Engineering", "Pune", 2021, 76000), ("Sofia Almeida", "Design", "Porto", 2020, 67000)],
        columns=["name", "department", "office", "start_year", "salary_usd"])
    budgets = pd.DataFrame(
        [("Design", 310000), ("Engineering", 520000), ("Finance", 180000), ("Repairs", 140000), ("Sales", 275000)],
        columns=["department", "budget_2026_usd"])
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        employees.to_excel(writer, sheet_name="Employees", index=False)
        budgets.to_excel(writer, sheet_name="Budgets", index=False)


if __name__ == "__main__":
    # Optional argument: another output folder
    OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    OUT.mkdir(exist_ok=True)
    make_pdf(OUT / "bluepeak_handbook.pdf")
    make_tables(OUT / "bluepeak_sales_2025.csv", OUT / "bluepeak_staff.xlsx")
    print("Created:", ", ".join(sorted(p.name for p in OUT.iterdir())))
