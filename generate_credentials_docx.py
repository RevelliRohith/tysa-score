import os
import django
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from accounts.models import User, RoleChoices, ScopedRole
from competition.models import JudgePanel
from config.districts import TELANGANA_DISTRICTS

def get_pwd(email):
    em = email.lower().strip()
    if em == 'admin@tysa.org':
        return 'admin123'
    elif em in ['cd@tysa.org', 'multirole@tysa.org']:
        return 'cd123'
    elif em == 'venue@tysa.org':
        return 'venue123'
    elif em.startswith('chief.'):
        return 'chief123'
    elif em.startswith('stage.'):
        return 'stage123'
    elif '.admin@tysa.org' in em or 'district' in em:
        return 'district123'
    else:
        return 'judge123'

def set_cell_shading(cell, color_hex):
    shading_elm = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{color_hex}"/>')
    cell._tc.get_or_add_tcPr().append(shading_elm)

def set_cell_margins(cell, top=100, bottom=100, left=150, right=150):
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement('w:tcMar')
    for m, val in [('top', top), ('bottom', bottom), ('left', left), ('right', right)]:
        node = OxmlElement(f'w:{m}')
        node.set(qn('w:w'), str(val))
        node.set(qn('w:type'), 'dxa')
        tcMar.append(node)
    tcPr.append(tcMar)

def build_document():
    doc = Document()

    # Page Margins
    for section in doc.sections:
        section.top_margin = Inches(0.7)
        section.bottom_margin = Inches(0.7)
        section.left_margin = Inches(0.75)
        section.right_margin = Inches(0.75)

    # Document Title
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_title = p_title.add_run("TELANGANA YOGASANA SPORTS ASSOCIATION (TYSA)")
    run_title.font.name = "Arial"
    run_title.font.size = Pt(16)
    run_title.font.bold = True
    run_title.font.color.rgb = RGBColor(0, 51, 102)

    p_sub = doc.add_paragraph()
    p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_sub = p_sub.add_run("Official Championship Login Credentials Directory\nEvent-Wise Arena Panels, Technical Desks & 33 District Officers")
    run_sub.font.name = "Arial"
    run_sub.font.size = Pt(11)
    run_sub.font.italic = True
    run_sub.font.color.rgb = RGBColor(80, 80, 80)

    # Info Notice Box
    p_info = doc.add_paragraph()
    p_info.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run_info = p_info.add_run("Portal URL: http://127.0.0.1:8027/accounts/login/\nCONFIDENTIAL: Strictly for authorized competition officials, judges, desk officers, and district coordinators.")
    run_info.font.name = "Arial"
    run_info.font.size = Pt(9.5)
    run_info.font.bold = True
    run_info.font.color.rgb = RGBColor(180, 50, 0)

    def add_credentials_table(headers, rows, col_widths=None):
        table = doc.add_table(rows=len(rows) + 1, cols=len(headers))
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False

        # Header Row
        hdr_cells = table.rows[0].cells
        for i, header_text in enumerate(headers):
            hdr_cells[i].text = header_text
            set_cell_shading(hdr_cells[i], "1A365D")  # Navy
            set_cell_margins(hdr_cells[i], top=120, bottom=120, left=150, right=150)
            p = hdr_cells[i].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            for r in p.runs:
                r.font.name = "Arial"
                r.font.size = Pt(9.5)
                r.font.bold = True
                r.font.color.rgb = RGBColor(255, 255, 255)

        # Data Rows
        for r_idx, row_data in enumerate(rows):
            row_cells = table.rows[r_idx + 1].cells
            bg_color = "F8FAFC" if (r_idx % 2 == 1) else "FFFFFF"
            for c_idx, val in enumerate(row_data):
                row_cells[c_idx].text = str(val)
                set_cell_shading(row_cells[c_idx], bg_color)
                set_cell_margins(row_cells[c_idx], top=80, bottom=80, left=150, right=150)
                p = row_cells[c_idx].paragraphs[0]
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                for r in p.runs:
                    r.font.name = "Arial"
                    r.font.size = Pt(9)
                    if c_idx == len(row_data) - 1:  # Password column
                        r.font.bold = True
                        r.font.color.rgb = RGBColor(150, 30, 30)

        # Apply Column Widths
        if col_widths:
            for row in table.rows:
                for idx, w in enumerate(col_widths):
                    row.cells[idx].width = Inches(w)

        doc.add_paragraph()

    # Section 1: Executive & Administrative Desks
    h1 = doc.add_heading(level=1)
    r1 = h1.add_run("1. Championship Administration & Key Central Desks")
    r1.font.name = "Arial"
    r1.font.color.rgb = RGBColor(0, 51, 102)

    admin_rows = []
    admins = User.objects.filter(is_superuser=True).distinct()
    for u in admins:
        admin_rows.append(["Super Admin", u.full_name or "System Administrator", u.email, get_pwd(u.email)])

    cds = User.objects.filter(scoped_roles__role=RoleChoices.CD).distinct()
    for u in cds:
        admin_rows.append(["Competition Director (CD)", u.full_name or "Competition Director", u.email, get_pwd(u.email)])

    venues = User.objects.filter(email='venue@tysa.org').distinct()
    for u in venues:
        admin_rows.append(["Venue Clearance Desk", u.full_name or "Venue Verification Officer", u.email, get_pwd(u.email)])

    add_credentials_table(
        ["Role / Capacity", "Official Name", "Login Email", "Password"],
        admin_rows,
        [2.2, 2.0, 2.0, 1.0]
    )

    # Section 2: Event-Wise Panels
    h2 = doc.add_heading(level=1)
    r2 = h2.add_run("2. Event-Wise Arena Panels (Arena 1 to Arena 8)")
    r2.font.name = "Arial"
    r2.font.color.rgb = RGBColor(0, 51, 102)

    panels = JudgePanel.objects.filter(is_active=True).order_by('id').select_related(
        'event_config', 'age_category', 'chief_judge', 'stage_manager',
        'time_judge', 'time_judge_2', 'evaluator', 'evaluator_2',
        'artistry_judge', 'artistry_judge_2', 'd1_judge', 'd2_judge', 'd3_judge', 'd4_judge', 'd5_judge'
    )

    for p in panels:
        ev_title = f"{p.stage_name} — {p.event_config.get_event_type_display()} ({'Boys' if p.gender == 'M' else 'Girls'}) — {p.age_category.name} [{p.round_type}]"
        
        h_p = doc.add_heading(level=2)
        r_p = h_p.add_run(ev_title)
        r_p.font.name = "Arial"
        r_p.font.size = Pt(11)
        r_p.font.color.rgb = RGBColor(0, 102, 102)

        role_list = [
            ("Chief Judge", p.chief_judge),
            ("Stage Manager", p.stage_manager),
            ("D1 Judge", p.d1_judge),
            ("D2 Judge", p.d2_judge),
            ("D3 Judge", p.d3_judge),
            ("D4 Judge", p.d4_judge),
            ("D5 Judge", p.d5_judge),
            ("Time Judge 1", p.time_judge),
            ("Time Judge 2", p.time_judge_2),
            ("Evaluator 1", p.evaluator),
            ("Evaluator 2", p.evaluator_2),
            ("Artistry Judge 1", p.artistry_judge),
            ("Artistry Judge 2", p.artistry_judge_2),
        ]

        p_rows = []
        for role_name, u in role_list:
            if u:
                p_rows.append([role_name, u.full_name or "Assigned Official", u.email, get_pwd(u.email)])

        add_credentials_table(
            ["Panel Seat / Role", "Official Name", "Login Email", "Password"],
            p_rows,
            [1.8, 2.3, 2.1, 1.0]
        )

    # Section 3: All 33 District Officers
    h3 = doc.add_heading(level=1)
    r3 = h3.add_run("3. District Officers Credentials (All 33 Telangana Districts)")
    r3.font.name = "Arial"
    r3.font.color.rgb = RGBColor(0, 51, 102)

    dist_rows = []
    for dist_name in TELANGANA_DISTRICTS:
        slug = dist_name.lower().replace(' ', '.').replace('-', '.')
        email = f"{slug}.admin@tysa.org"
        u = User.objects.filter(email=email).first()
        name = u.full_name if (u and u.full_name) else f"{dist_name} District Official"
        dist_rows.append([dist_name, name, email, get_pwd(email)])

    add_credentials_table(
        ["District Name", "District Official Title", "Login Email", "Password"],
        dist_rows,
        [2.0, 2.2, 2.1, 0.9]
    )

    # Section 4: Master All Users Directory (Summary Alphabetical)
    h4 = doc.add_heading(level=1)
    r4 = h4.add_run("4. Master All-Users Alphabetical Directory")
    r4.font.name = "Arial"
    r4.font.color.rgb = RGBColor(0, 51, 102)

    all_users = User.objects.all().order_by('email')
    master_rows = []
    for u in all_users:
        roles = list(ScopedRole.objects.filter(user=u).values_list('role', flat=True))
        role_label = ", ".join(roles) if roles else ("Super Admin" if u.is_superuser else "Official / Judge")
        master_rows.append([u.email, u.full_name or "—", role_label, get_pwd(u.email)])

    add_credentials_table(
        ["Email Address", "Full Name", "Primary Role(s)", "Password"],
        master_rows,
        [2.3, 2.1, 1.8, 1.0]
    )

    out_path = r"C:\Users\My Files\Desktop\tysa-score\TYSA_Championship_All_Credentials.docx"
    doc.save(out_path)
    print("SUCCESS: Document generated at", out_path)

if __name__ == '__main__':
    build_document()
