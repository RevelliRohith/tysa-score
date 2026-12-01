import os
import django
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, Image, KeepTogether, HRFlowable
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.pdfgen import canvas

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

pdf_path = os.path.abspath('docs/pdf_manuals/TYSA_Role_Wise_Login_Credentials.pdf')

class NumberedCanvas(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_decorations(num_pages)
            super().showPage()
        super().save()

    def draw_page_decorations(self, page_count):
        self.saveState()
        self.setFont('Helvetica-Bold', 8)
        self.setFillColor(colors.HexColor('#0F766E'))
        self.drawString(36, 812, 'TYSA YOGASANA CHAMPIONSHIP MANAGEMENT SYSTEM')
        self.setFont('Helvetica', 8)
        self.setFillColor(colors.HexColor('#64748B'))
        self.drawRightString(559, 812, 'ROLE-WISE LOGIN CREDENTIALS & ACCESS DIRECTORY')
        self.setStrokeColor(colors.HexColor('#CBD5E1'))
        self.setLineWidth(0.6)
        self.line(36, 804, 559, 804)

        # Footer
        self.line(36, 45, 559, 45)
        self.setFont('Helvetica-Bold', 7.5)
        self.setFillColor(colors.HexColor('#DC2626'))
        self.drawString(36, 32, 'OFFICIAL & CONFIDENTIAL')
        self.setFont('Helvetica', 7.5)
        self.setFillColor(colors.HexColor('#64748B'))
        self.drawString(145, 32, '— Change initial passwords prior to tournament deployment. Internal distribution only.')
        page_text = f'Page {self._pageNumber} of {page_count}'
        self.drawRightString(559, 32, page_text)
        self.restoreState()

doc = SimpleDocTemplate(
    pdf_path,
    pagesize=A4,
    leftMargin=36,
    rightMargin=36,
    topMargin=46,
    bottomMargin=52
)

styles = getSampleStyleSheet()

title_style = ParagraphStyle(
    'DocTitle',
    parent=styles['Normal'],
    fontName='Helvetica-Bold',
    fontSize=18,
    leading=22,
    textColor=colors.HexColor('#0F172A'),
    alignment=1
)

subtitle_style = ParagraphStyle(
    'DocSubtitle',
    parent=styles['Normal'],
    fontName='Helvetica-Bold',
    fontSize=10,
    leading=14,
    textColor=colors.HexColor('#0F766E'),
    alignment=1
)

meta_style = ParagraphStyle(
    'DocMeta',
    parent=styles['Normal'],
    fontName='Helvetica',
    fontSize=8.5,
    leading=12,
    textColor=colors.HexColor('#64748B'),
    alignment=1
)

h1_style = ParagraphStyle(
    'Heading1',
    parent=styles['Normal'],
    fontName='Helvetica-Bold',
    fontSize=12,
    leading=16,
    textColor=colors.HexColor('#0F766E'),
    spaceBefore=10,
    spaceAfter=6
)

p_style = ParagraphStyle(
    'Body',
    parent=styles['Normal'],
    fontName='Helvetica',
    fontSize=8.5,
    leading=12,
    textColor=colors.HexColor('#334155')
)

th_style = ParagraphStyle(
    'TH',
    parent=styles['Normal'],
    fontName='Helvetica-Bold',
    fontSize=8,
    leading=10,
    textColor=colors.white,
    alignment=1
)

td_role_style = ParagraphStyle(
    'TDRole',
    parent=styles['Normal'],
    fontName='Helvetica-Bold',
    fontSize=7.5,
    leading=10,
    textColor=colors.HexColor('#0F766E')
)

td_name_style = ParagraphStyle(
    'TDName',
    parent=styles['Normal'],
    fontName='Helvetica',
    fontSize=7.5,
    leading=10,
    textColor=colors.HexColor('#0F172A')
)

td_code_style = ParagraphStyle(
    'TDCode',
    parent=styles['Normal'],
    fontName='Courier-Bold',
    fontSize=7.5,
    leading=9,
    textColor=colors.HexColor('#1E293B')
)

td_pwd_style = ParagraphStyle(
    'TDPwd',
    parent=styles['Normal'],
    fontName='Courier-Bold',
    fontSize=7.5,
    leading=9,
    textColor=colors.HexColor('#B91C1C')
)

story = []

# Title Banner
story.append(Spacer(1, 4))
story.append(Paragraph('TELANGANA YOGASANA SPORTS ASSOCIATION', subtitle_style))
story.append(Spacer(1, 2))
story.append(Paragraph('Official System Role-Wise Credentials & Access Guide', title_style))
story.append(Spacer(1, 3))
story.append(Paragraph('Verified Seeded Accounts, Permitted Routes & Security Policy | Port 8027', meta_style))
story.append(Spacer(1, 10))

# Warning callout
notice_data = [
    [
        Paragraph(
            '<b>SECURITY NOTICE & USAGE DIRECTIVE:</b> The credentials documented below are the pre-configured system and championship operational accounts. '
            'All officials must log in via <b>/accounts/login/</b> or their respective role portal. Change all default passwords immediately following tournament staging. '
            'Never share judging or chief judge credentials across unassigned tablets.',
            p_style
        )
    ]
]
t_notice = Table(notice_data, colWidths=[523])
t_notice.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#FEF2F2')),
    ('BOX', (0,0), (-1,-1), 1, colors.HexColor('#F87171')),
    ('PADDING', (0,0), (-1,-1), 8),
]))
story.append(t_notice)
story.append(Spacer(1, 12))

# 1. Executive, Administration & Verification Roles Table
story.append(Paragraph('1. Executive, Competition Direction & Administrative Accounts', h1_style))
exec_rows = [
    [Paragraph('Role / Responsibility', th_style), Paragraph('Official Name', th_style), Paragraph('Login Email / ID', th_style), Paragraph('Default Password', th_style), Paragraph('Assigned Scope & Permissions', th_style)]
]

exec_list = [
    ('System Administrator', 'Dr. K. Srinivas Rao', 'admin@tysa.org', 'Admin configured', 'Full root authority, championship setup, roles & settings'),
    ('Competition Director (CD)', 'Prof. Ananya Sharma', 'cd@tysa.org', 'cd123', 'Draw generation, master roll lock, corrections & final sign-off'),
    ('Venue Clearance Desk', 'Smt. Kavitha Reddy', 'venue@tysa.org', 'venue123', 'Aadhaar, identity document verification & desk clearance'),
    ('Jury Official', 'Sri B. Chandrasekhar', 'jury@tysa.org', 'judge123', 'Official appeals deliberation, camera review & protest decisions'),
    ('General Stage Desk', 'Smt. Radhika Nair', 'stage@tysa.org', 'stage123', 'Central arena caller, batch management & timing coordination'),
]

for r, n, e, p, s in exec_list:
    exec_rows.append([
        Paragraph(r, td_role_style),
        Paragraph(n, td_name_style),
        Paragraph(e, td_code_style),
        Paragraph(p, td_pwd_style),
        Paragraph(s, td_name_style)
    ])

t_exec = Table(exec_rows, colWidths=[105, 105, 115, 75, 123])
t_exec.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0F766E')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ('PADDING', (0,0), (-1,-1), 4),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_exec)
story.append(Spacer(1, 12))

# 2. Stage Managers by Event & Mat
story.append(Paragraph('2. Stage Managers (Floor Coordinators by Discipline & Gender)', h1_style))
sm_rows = [
    [Paragraph('Stage Allocation', th_style), Paragraph('Stage Manager Name', th_style), Paragraph('Login Email', th_style), Paragraph('Default Password', th_style), Paragraph('Active Stage Scope', th_style)]
]

sm_list = [
    ('Stage 1 - Traditional Boys', 'Smt. Radhika Nair', 'stage.trad.m@tysa.org', 'stage123', 'Panel 10 (Boys Sub-Jr / Jr Traditional)'),
    ('Stage 1 - Traditional Girls', 'Sri P. Mohan', 'stage.trad.f@tysa.org', 'stage123', 'Panel 20 (Girls Sub-Jr / Jr Traditional)'),
    ('Stage 2 - Artistic Single Boys', 'Sri G. Rajesh', 'stage.art.single.m@tysa.org', 'stage123', 'Panel 30 (Boys Artistic Single)'),
    ('Stage 2 - Artistic Single Girls', 'Smt. Anitha Rao', 'stage.art.single.f@tysa.org', 'stage123', 'Panel 40 (Girls Artistic Single)'),
    ('Stage 3 - Artistic Pair Boys', 'Sri K. Venkat', 'stage.art.pair.m@tysa.org', 'stage123', 'Panel 31 (Boys Artistic Pair)'),
    ('Stage 3 - Artistic Pair Girls', 'Smt. Madhavi Latha', 'stage.art.pair.f@tysa.org', 'stage123', 'Panel 32 (Girls Artistic Pair)'),
    ('Stage 4 - Rhythmic Pair Boys', 'Sri T. Ramesh', 'stage.rhyth.pair.m@tysa.org', 'stage123', 'Panel 33 (Boys Rhythmic Pair)'),
    ('Stage 4 - Rhythmic Pair Girls', 'Smt. Shailaja Rani', 'stage.rhyth.pair.f@tysa.org', 'stage123', 'Panel 34 (Girls Rhythmic Pair)'),
]

for r, n, e, p, s in sm_list:
    sm_rows.append([
        Paragraph(r, td_role_style),
        Paragraph(n, td_name_style),
        Paragraph(e, td_code_style),
        Paragraph(p, td_pwd_style),
        Paragraph(s, td_name_style)
    ])

t_sm = Table(sm_rows, colWidths=[115, 105, 120, 65, 118])
t_sm.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0284C7')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ('PADDING', (0,0), (-1,-1), 4),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_sm)
story.append(Spacer(1, 12))

# 3. Chief Judges by Event
story.append(Paragraph('3. Chief Judges (Panel Supervisors & Verdict Authorizers)', h1_style))
cj_rows = [
    [Paragraph('Panel Assignment', th_style), Paragraph('Chief Judge Name', th_style), Paragraph('Login Email', th_style), Paragraph('Default Password', th_style), Paragraph('Authorization Scope', th_style)]
]

cj_list = [
    ('Traditional Boys Panel', 'Dr. V. Nageshwar Rao', 'chief.trad.m@tysa.org', 'chief123', 'D1-D4 review, Evaluator incidents approval'),
    ('Traditional Girls Panel', 'Dr. Sunita Reddy', 'chief.trad.f@tysa.org', 'chief123', 'D1-D4 review, hold duration validation'),
    ('Artistic Single Boys Panel', 'Sri R. Venkatraman', 'chief.art.single.m@tysa.org', 'chief123', 'Artistry & Difficulty score review'),
    ('Artistic Single Girls Panel', 'Smt. Lakshmi Devi', 'chief.art.single.f@tysa.org', 'chief123', 'Artistry & Difficulty score review'),
    ('Artistic Pair Boys Panel', 'Judge B. Chandrasekhar', 'chief.art.pair.m@tysa.org', 'chief123', 'Dual athlete execution & formation review'),
    ('Artistic Pair Girls Panel', 'Judge Geetha Rani', 'chief.art.pair.f@tysa.org', 'chief123', 'Dual athlete execution & formation review'),
    ('Rhythmic Pair Boys Panel', 'Sri M. Ramesh', 'chief.rhyth.pair.m@tysa.org', 'chief123', 'Synchronization & body touch penalty review'),
    ('Rhythmic Pair Girls Panel', 'Judge Sujatha Varma', 'chief.rhyth.pair.f@tysa.org', 'chief123', 'Synchronization & body touch penalty review'),
]

for r, n, e, p, s in cj_list:
    cj_rows.append([
        Paragraph(r, td_role_style),
        Paragraph(n, td_name_style),
        Paragraph(e, td_code_style),
        Paragraph(p, td_pwd_style),
        Paragraph(s, td_name_style)
    ])

t_cj = Table(cj_rows, colWidths=[115, 105, 120, 65, 118])
t_cj.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#7C3AED')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ('PADDING', (0,0), (-1,-1), 4),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_cj)

story.append(PageBreak())

# Page 2: Judges & District Users
story.append(Paragraph('4. Technical Officials: Difficulty Judges, Evaluators, Artistry & Timekeepers', h1_style))
t_judges_rows = [
    [Paragraph('Role / Seat', th_style), Paragraph('Official Name', th_style), Paragraph('Login Email', th_style), Paragraph('Default Password', th_style), Paragraph('Primary Judging Responsibility', th_style)]
]

judge_sample = [
    ('Judge D1', 'Smt. Lakshmi Devi', 'd1@tysa.org', 'judge123', 'Traditional / Artistic Pair Difficulty Judge 1'),
    ('Judge D2', 'Sri R. Venkatraman', 'd2@tysa.org', 'judge123', 'Traditional / Artistic Pair Difficulty Judge 2'),
    ('Judge D3', 'Dr. Sunita Reddy', 'd3@tysa.org', 'judge123', 'Traditional / Artistic Pair Difficulty Judge 3'),
    ('Judge D4', 'Sri M. Ramesh', 'd4@tysa.org', 'judge123', 'Traditional / Artistic Pair Difficulty Judge 4'),
    ('Timekeeper 1', 'Sri K. Prakash', 'time@tysa.org', 'judge123', 'Stopwatch hold duration capture (5s - 15s)'),
    ('Timekeeper 2', 'Time Judge 2', 'tj2@tysa.org', 'judge123', 'Secondary hold time verification'),
    ('Evaluator / Camera', 'Smt. Priya Varun', 'evaluator@tysa.org', 'judge123', 'Asana validity, sequence skips & dress code'),
    ('Artistry Judge', 'Sri Arvind Swamy', 'artistry@tysa.org', 'judge123', 'Musical rhythm, presentation & artistic flow'),
    ('Evaluator (Pair Boys)', 'Artistic Evaluator', 'evaluator.artistic.pair.m@tysa.org', 'judge123', 'Pair formations & body touch verification'),
    ('Judge 22 (Rhythmic D1)', 'Judge G. Thirupathi', 'judge22@tysa.org', 'judge123', 'Rhythmic Pair synchronized execution D1'),
    ('Judge 23 (Rhythmic D2)', 'Judge E. Saritha', 'judge23@tysa.org', 'judge123', 'Rhythmic Pair synchronized execution D2'),
    ('Judge 24 (Rhythmic D3)', 'Judge M. Mallesh', 'judge24@tysa.org', 'judge123', 'Rhythmic Pair synchronized execution D3'),
    ('Judge 25 (Rhythmic D4)', 'Judge A. Anuradha', 'judge25@tysa.org', 'judge123', 'Rhythmic Pair synchronized execution D4'),
]

for r, n, e, p, s in judge_sample:
    t_judges_rows.append([
        Paragraph(r, td_role_style),
        Paragraph(n, td_name_style),
        Paragraph(e, td_code_style),
        Paragraph(p, td_pwd_style),
        Paragraph(s, td_name_style)
    ])

t_j = Table(t_judges_rows, colWidths=[105, 105, 120, 65, 128])
t_j.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0D9488')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ('PADDING', (0,0), (-1,-1), 3.5),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_j)
story.append(Spacer(1, 12))

# 5. District Approval Users
story.append(Paragraph('5. District Association Approval Accounts (All 33 Districts of Telangana)', h1_style))
p_dist_info = Paragraph(
    'All 33 district associations possess an official <b>DISTRICT_USER</b> account configured with the universal initial password <b>district123</b>. '
    'District secretaries can only view, approve, and reject athlete registrations originating within their assigned district boundaries.',
    p_style
)
story.append(p_dist_info)
story.append(Spacer(1, 6))

dist_rows = [
    [Paragraph('District', th_style), Paragraph('Official Email', th_style), Paragraph('Initial Password', th_style), Paragraph('District', th_style), Paragraph('Official Email', th_style), Paragraph('Initial Password', th_style)]
]

districts = [
    ('Adilabad', 'adilabad.admin@tysa.org'), ('Bhadradri Kothagudem', 'bhadradri.kothagudem.admin@tysa.org'),
    ('Hanumakonda', 'hanumakonda.admin@tysa.org'), ('Hyderabad', 'hyderabad.admin@tysa.org'),
    ('Jagtial', 'jagtial.admin@tysa.org'), ('Jangaon', 'jangaon.admin@tysa.org'),
    ('Jayashankar Bhupalpally', 'jayashankar.bhupalpally.admin@tysa.org'), ('Jogulamba Gadwal', 'jogulamba.gadwal.admin@tysa.org'),
    ('Kamareddy', 'kamareddy.admin@tysa.org'), ('Karimnagar', 'karimnagar.admin@tysa.org'),
    ('Khammam', 'khammam.admin@tysa.org'), ('Kumuram Bheem Asifabad', 'kumuram.bheem.asifabad.admin@tysa.org'),
    ('Mahabubabad', 'mahabubabad.admin@tysa.org'), ('Mahabubnagar', 'mahabubnagar.admin@tysa.org'),
    ('Mancherial', 'mancherial.admin@tysa.org'), ('Medak', 'medak.admin@tysa.org'),
    ('Medchal-Malkajgiri', 'medchal.malkajgiri.admin@tysa.org'), ('Mulugu', 'mulugu.admin@tysa.org'),
    ('Nagarkurnool', 'nagarkurnool.admin@tysa.org'), ('Nalgonda', 'nalgonda.admin@tysa.org'),
    ('Narayanpet', 'narayanpet.admin@tysa.org'), ('Nirmal', 'nirmal.admin@tysa.org'),
    ('Nizamabad', 'nizamabad.admin@tysa.org'), ('Peddapalli', 'peddapalli.admin@tysa.org'),
    ('Rajanna Sircilla', 'rajanna.sircilla.admin@tysa.org'), ('Rangareddy', 'rangareddy.admin@tysa.org'),
    ('Sangareddy', 'sangareddy.admin@tysa.org'), ('Siddipet', 'siddipet.admin@tysa.org'),
    ('Suryapet', 'suryapet.admin@tysa.org'), ('Vikarabad', 'vikarabad.admin@tysa.org'),
    ('Wanaparthy', 'wanaparthy.admin@tysa.org'), ('Warangal', 'warangal.admin@tysa.org'),
]

for i in range(0, len(districts), 2):
    d1_name, d1_mail = districts[i]
    if i + 1 < len(districts):
        d2_name, d2_mail = districts[i+1]
    else:
        d2_name, d2_mail = ('Yadadri Bhuvanagiri', 'yadadri.bhuvanagiri.admin@tysa.org')
    
    dist_rows.append([
        Paragraph(d1_name, td_name_style),
        Paragraph(d1_mail, td_code_style),
        Paragraph('district123', td_pwd_style),
        Paragraph(d2_name, td_name_style),
        Paragraph(d2_mail, td_code_style),
        Paragraph('district123', td_pwd_style),
    ])

t_dist = Table(dist_rows, colWidths=[80, 130, 52, 80, 130, 51])
t_dist.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#334155')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ('PADDING', (0,0), (-1,-1), 2.5),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_dist)

doc.build(story, canvasmaker=NumberedCanvas)
print('Generated docs/pdf_manuals/TYSA_Role_Wise_Login_Credentials.pdf successfully!')
