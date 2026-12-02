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

pdf_path = os.path.abspath('docs/pdf_manuals/TYSA_Admin_Manual.pdf')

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
        self.drawRightString(559, 812, 'SYSTEM ADMINISTRATOR & COMPETITION DIRECTOR MANUAL')
        self.setStrokeColor(colors.HexColor('#CBD5E1'))
        self.setLineWidth(0.6)
        self.line(36, 804, 559, 804)

        # Footer
        self.line(36, 45, 559, 45)
        self.setFont('Helvetica-Bold', 7.5)
        self.setFillColor(colors.HexColor('#0F766E'))
        self.drawString(36, 32, 'TELANGANA YOGASANA SPORTS ASSOCIATION')
        self.setFont('Helvetica', 7.5)
        self.setFillColor(colors.HexColor('#64748B'))
        self.drawString(245, 32, '— Administrative Operations & Technical Architecture Manual.')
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
    'DocTitle', parent=styles['Normal'],
    fontName='Helvetica-Bold', fontSize=18, leading=22,
    textColor=colors.HexColor('#0F172A'), alignment=1
)
subtitle_style = ParagraphStyle(
    'DocSubtitle', parent=styles['Normal'],
    fontName='Helvetica-Bold', fontSize=10.5, leading=14,
    textColor=colors.HexColor('#0F766E'), alignment=1
)
h1_style = ParagraphStyle(
    'Heading1', parent=styles['Normal'],
    fontName='Helvetica-Bold', fontSize=12, leading=16,
    textColor=colors.HexColor('#0F766E'), spaceBefore=10, spaceAfter=4
)
h2_style = ParagraphStyle(
    'Heading2', parent=styles['Normal'],
    fontName='Helvetica-Bold', fontSize=9.5, leading=13,
    textColor=colors.HexColor('#0284C7'), spaceBefore=6, spaceAfter=2
)
p_style = ParagraphStyle(
    'Body', parent=styles['Normal'],
    fontName='Helvetica', fontSize=8.2, leading=11.5,
    textColor=colors.HexColor('#334155')
)
th_style = ParagraphStyle(
    'TH', parent=styles['Normal'],
    fontName='Helvetica-Bold', fontSize=8, leading=10,
    textColor=colors.white, alignment=1
)
td_bold = ParagraphStyle(
    'TDBold', parent=styles['Normal'],
    fontName='Helvetica-Bold', fontSize=7.8, leading=10,
    textColor=colors.HexColor('#0F172A')
)
td_text = ParagraphStyle(
    'TDText', parent=styles['Normal'],
    fontName='Helvetica', fontSize=7.8, leading=10,
    textColor=colors.HexColor('#334155')
)

def add_img(img_name, caption, w=440, h=190):
    p = os.path.abspath(os.path.join('docs/screenshots', img_name))
    if not os.path.exists(p):
        p = os.path.abspath(os.path.join('docs/screenshots_fresh', img_name))
    if os.path.exists(p):
        return [
            Spacer(1, 4),
            Table([[Image(p, width=w, height=h)]], colWidths=[523], style=[('ALIGN', (0,0), (-1,-1), 'CENTER')]),
            Spacer(1, 2),
            Paragraph(f'<i>Figure: {caption}</i>', ParagraphStyle('Cap', parent=p_style, fontSize=7.5, alignment=1, textColor=colors.HexColor('#64748B'))),
            Spacer(1, 6)
        ]
    return [Spacer(1, 4)]

story = []

# Title Banner
story.append(Spacer(1, 4))
story.append(Paragraph('TELANGANA YOGASANA SPORTS ASSOCIATION', subtitle_style))
story.append(Spacer(1, 2))
story.append(Paragraph('System Administrator & Competition Director Manual', title_style))
story.append(Spacer(1, 4))
story.append(Paragraph('Technical Operations, Championship Configuration, Draws, Panels & Governance | Port 8027', p_style))
story.append(Spacer(1, 8))

# Section 1
story.append(Paragraph('1. System Architecture & Active Championship Workspace', h1_style))
story.append(Paragraph(
    'The TYSA platform is built on Django with multi-tenant championship scoping. All operational data—including athlete registrations, '
    'district draws, judge assignments, and score submissions—is partitioned by Championship ID. '
    'Administrators select the active championship via <b>/championships/</b> or switch dynamically via <b>/championships/switch/&lt;id&gt;/</b>.',
    p_style
))
story.extend(add_img('02_Admin_Dashboard.png', 'System Administrator Master Dashboard with Module Navigation', 450, 185))

# Section 2
story.append(Paragraph('2. Championship Setup, Age Categories & Syllabus Configuration', h1_style))
story.append(Paragraph(
    'Championship setup requires configuring four key parameters: (1) Official Championship Details & Venue at <b>/championships/create/</b>, '
    '(2) Event Disciplines (Traditional, Artistic Single, Artistic Pair, Rhythmic Pair) at <b>/championships/&lt;id&gt;/setup/</b>, '
    '(3) Age Category DOB Cutoffs (Sub-Junior, Junior, Senior, Masters), and (4) Official Branding & Stationery at <b>/championships/&lt;id&gt;/branding/</b>.',
    p_style
))
story.extend(add_img('03_Championship_Setup.png', 'Championship Setup, Age Category Matrix & Event Configuration', 450, 180))

story.append(PageBreak())

# Section 3: Users, Scoped Roles & Permissions
story.append(Paragraph('3. User Management, Scoped Roles & Credential Governance', h1_style))
story.append(Paragraph(
    'Users are created at <b>/accounts/users/</b>. Role assignment uses fine-grained scoping via the <code>ScopedRole</code> model. '
    'For example, a District User must be linked to their specific district foreign key, while a Stage Manager is linked to their stage panel. '
    'Administrators can reveal, reset, and print credential sheets for all assigned officials at <b>/judges/credentials/</b>.',
    p_style
))
story.extend(add_img('04_Users_and_Permissions.png', 'Role Scoping and User Permission Governance Panel', 450, 180))

# Section 4: CD District Draw & Master Roll
story.append(Paragraph('4. District Draw Generation & Chest Number Allocation', h1_style))
story.append(Paragraph(
    'The Competition Director (CD) operates the draw module at <b>/competition/draw/</b>. '
    'Only athletes with verified venue status (<code>VENUE_VERIFIED</code>) enter the draw. '
    'The system executes a balanced district dispersion algorithm, rotating athletes from competing districts across early, middle, and late slots. '
    'Unique chest numbers are generated and locked. Master rolls are published at <b>/competition/master-roll/</b>.',
    p_style
))
story.extend(add_img('14_District_Draw_and_Master_Roll.png', 'District Draw Generator and Finalized Master Roll View', 450, 180))

story.append(PageBreak())

# Section 5: Judge Panel Assignments
story.append(Paragraph('5. Judge Panel Assignment & Seat Allocation', h1_style))
story.append(Paragraph(
    'At <b>/competition/panels/</b>, the CD configures multi-judge panels for every stage. '
    'A certified panel requires: (1) Difficulty Judges D1, D2, D3, D4, (2) Timekeeper 1 & 2, (3) Evaluator / Camera Referee, '
    '(4) Artistry Judges (for music events), and (5) Chief Judge. '
    'The system performs real-time validation to ensure no incomplete panels are pushed to the stage.',
    p_style
))
story.extend(add_img('15_CD_Judge_Panel_Assignment.png', 'Judge Panel Assignment Console with Multi-Seat Mapping', 450, 185))

# Section 6: Post-Submission Corrections & Audit Logs
story.append(Paragraph('6. Scoring Corrections, Audits & Championship Sign-Off', h1_style))
story.append(Paragraph(
    'Clerical score entry errors post-submission can only be corrected through formal authorization at <b>/cd/corrections/</b>. '
    'The CD reviews original marks, proposed modifications, and timestamps. Approved adjustments automatically recalculate totals and ranks. '
    'Every system event—from registration approval to score modification—is recorded in the immutable audit log at <b>/audit/</b>.',
    p_style
))
story.extend(add_img('26_CD_Correction_and_Finalisation.png', 'Competition Director Score Correction and Finalization Interface', 450, 185))

doc.build(story, canvasmaker=NumberedCanvas)
print('Generated docs/pdf_manuals/TYSA_Admin_Manual.pdf successfully!')
