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

pdf_path = os.path.abspath('docs/pdf_manuals/TYSA_Quick_Start_Guide.pdf')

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
        self.drawString(36, 812, 'TYSA YOGASANA CHAMPIONSHIP MANAGEMENT SOFTWARE')
        self.setFont('Helvetica', 8)
        self.setFillColor(colors.HexColor('#64748B'))
        self.drawRightString(559, 812, 'QUICK START FIELD OPERATIONS GUIDE')
        self.setStrokeColor(colors.HexColor('#CBD5E1'))
        self.setLineWidth(0.6)
        self.line(36, 804, 559, 804)

        # Footer
        self.line(36, 45, 559, 45)
        self.setFont('Helvetica-Bold', 7.5)
        self.setFillColor(colors.HexColor('#0F766E'))
        self.drawString(36, 32, 'TELANGANA YOGASANA SPORTS ASSOCIATION (TYSA)')
        self.setFont('Helvetica', 7.5)
        self.setFillColor(colors.HexColor('#64748B'))
        self.drawString(255, 32, '— Field Deployment Edition. Certified for COP 2025-2026.')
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
    fontSize=10.5,
    leading=14,
    textColor=colors.HexColor('#0F766E'),
    alignment=1
)

h1_style = ParagraphStyle(
    'Heading1',
    parent=styles['Normal'],
    fontName='Helvetica-Bold',
    fontSize=11.5,
    leading=15,
    textColor=colors.HexColor('#0F766E'),
    spaceBefore=8,
    spaceAfter=4
)

p_style = ParagraphStyle(
    'Body',
    parent=styles['Normal'],
    fontName='Helvetica',
    fontSize=8.2,
    leading=11.5,
    textColor=colors.HexColor('#334155')
)

step_num_style = ParagraphStyle(
    'StepNum',
    parent=styles['Normal'],
    fontName='Helvetica-Bold',
    fontSize=9,
    leading=11,
    textColor=colors.HexColor('#0F766E')
)

step_title_style = ParagraphStyle(
    'StepTitle',
    parent=styles['Normal'],
    fontName='Helvetica-Bold',
    fontSize=8.5,
    leading=11,
    textColor=colors.HexColor('#0F172A')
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

story = []

# Title Banner
story.append(Spacer(1, 4))
story.append(Paragraph('TELANGANA YOGASANA SPORTS ASSOCIATION', subtitle_style))
story.append(Spacer(1, 2))
story.append(Paragraph('Tournament Day Quick Start Field Guide', title_style))
story.append(Spacer(1, 4))
story.append(Paragraph('Essential 10-Step Operational Checklist from Registration to Results | Port 8027', p_style))
story.append(Spacer(1, 8))

# Quick Steps Table
steps_data = [
    [Paragraph('Step', th_style), Paragraph('Operational Phase', th_style), Paragraph('Key Actors', th_style), Paragraph('Official Route & Action Instructions', th_style)],
    
    [Paragraph('01', step_num_style), Paragraph('Athlete Online Entry', step_title_style), Paragraph('Athletes / Coaches', p_style),
     Paragraph('Navigate to <b>/register/athlete/step-1/</b>. Fill personal info, upload photo and birth proof, select event (Traditional / Artistic / Rhythmic), choose declared asanas from catalogue, and receive Permanent Athlete Key.', p_style)],
    
    [Paragraph('02', step_num_style), Paragraph('District Secretary Approval', step_title_style), Paragraph('District Secretaries', p_style),
     Paragraph('Login at <b>/accounts/login/</b> with <i>&lt;district&gt;.admin@tysa.org</i> (pwd: <i>district123</i>). Go to <b>/district/approvals/</b>, verify athlete documents, and click <b>Approve</b> or <b>Reject</b> with reason.', p_style)],
    
    [Paragraph('03', step_num_style), Paragraph('Venue Desk Verification', step_title_style), Paragraph('Venue Desk Staff', p_style),
     Paragraph('Login with <i>venue@tysa.org</i> (pwd: <i>venue123</i>) at <b>/venue/verification/</b>. Check original Aadhaar, confirm payment status, and mark <b>Clear / Verify</b>. Only cleared entries enter the draw.', p_style)],
    
    [Paragraph('04', step_num_style), Paragraph('CD District Draw', step_title_style), Paragraph('Competition Director', p_style),
     Paragraph('Login with <i>cd@tysa.org</i> (pwd: <i>cd123</i>) at <b>/competition/draw/</b>. Select event category, click <b>Generate Balanced Draw</b>. Chest numbers are generated automatically. Click <b>Finalize Draw</b>.', p_style)],
    
    [Paragraph('05', step_num_style), Paragraph('Master Roll & ID Cards', step_title_style), Paragraph('CD / Secretariat', p_style),
     Paragraph('Open <b>/competition/master-roll/</b> to print official desk sheets. Go to <b>/athletes/id-cards/batch/</b> to batch print athlete lanyard ID cards with photos, chest numbers, and QR codes.', p_style)],
    
    [Paragraph('06', step_num_style), Paragraph('Panel Assignment & Tablets', step_title_style), Paragraph('Admin / CD', p_style),
     Paragraph('Go to <b>/competition/panels/</b>. Assign D1-D4 judges, Timekeeper, Evaluator, Artistry, and Chief Judge to each mat. Distribute judging tablets logged in via <b>/judges/portal/</b>.', p_style)],
    
    [Paragraph('07', step_num_style), Paragraph('Stage Call & Batch Push', step_title_style), Paragraph('Stage Managers', p_style),
     Paragraph('Login with <i>stage.&lt;event&gt;@tysa.org</i> at <b>/competition/stage/</b>. Check-in athletes in holding area. When mat is ready, click <b>Push Batch to Judges</b> to simultaneously trigger judge consoles.', p_style)],
    
    [Paragraph('08', step_num_style), Paragraph('Live Scoring & Penalties', step_title_style), Paragraph('D-Judges, Time & Evaluator', p_style),
     Paragraph('Judges enter posture/stability marks (0.25 steps). Timekeepers record holds (&ge;5s). Evaluators flag invalid asanas or sequence skips. Scores auto-save in real time via AJAX without reload.', p_style)],
    
    [Paragraph('09', step_num_style), Paragraph('Chief Judge & CD Sign-Off', step_title_style), Paragraph('Chief Judge & CD', p_style),
     Paragraph('Chief Judge inspects score variance at <b>/scoring/chief-judge/</b> and approves batch. CD validates final score at <b>/cd/dashboard/</b> and clicks <b>Finalize Performance</b> to publish results.', p_style)],
    
    [Paragraph('10', step_num_style), Paragraph('Public Display & Certificates', step_title_style), Paragraph('Arena Displays / Announcers', p_style),
     Paragraph('Spectators view live scores on <b>/display/live/</b>. Scoreboard updates at <b>/results/scoreboard/</b>. Generate verifiable QR certificates at <b>/certificates/generate/</b> and trophy tallies at <b>/reports/trophies/</b>.', p_style)],
]

t_steps = Table(steps_data, colWidths=[24, 105, 80, 314])
t_steps.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0F766E')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('VALIGN', (0,0), (-1,-1), 'TOP'),
    ('PADDING', (0,0), (-1,-1), 4),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_steps)
story.append(Spacer(1, 10))

# Scoring Formulas Quick Box
story.append(Paragraph('Official Code of Points (COP) Scoring Quick Formulations', h1_style))
formula_data = [
    [
        Paragraph('<b>Traditional Discipline:</b><br/>Item Score = (Posture [Max 6.0] + Stability [Max 2.0] + Timing Hold [Max 2.0]) &times; Base Value.<br/><i>Timing Hold: &lt;5s = 0.00 | 5-6.99s = 0.50 | 7-9.99s = 1.00 | 10-14.99s = 1.50 | 15s+ = 2.00 marks.</i>', p_style),
        Paragraph('<b>Artistic Pair Discipline:</b><br/>Item Mark = [ ((Player 1 Exec + Player 2 Exec) / 2) + Formation Exec ] / 2.<br/><i>Total time: 150-180 seconds. Minimum hold: 5 seconds per asana/formation. Both athletes must perform different postures.</i>', p_style),
    ],
    [
        Paragraph('<b>Artistic Single Discipline:</b><br/>Performance Total = (Difficulty Average &times; Optional BV Sum) + Artistry Total - Evaluator & Time Deductions.<br/><i>Total time: 150-180s. Under/overtime penalty: -1.0 mark per 5-second bracket.</i>', p_style),
        Paragraph('<b>Rhythmic Pair Discipline:</b><br/>Item Mark = [ (Player 1 Exec + Player 2 Exec) / 2 ] &times; Shared Base Value.<br/><i>Total time: 150-180s. Identical synchronized asanas. No physical body contact permitted between athletes.</i>', p_style),
    ]
]
t_formula = Table(formula_data, colWidths=[256, 257])
t_formula.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#F0FDFA')),
    ('BOX', (0,0), (-1,-1), 0.8, colors.HexColor('#0F766E')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#99F6E4')),
    ('PADDING', (0,0), (-1,-1), 5),
]))
story.append(t_formula)

doc.build(story, canvasmaker=NumberedCanvas)
print('Generated docs/pdf_manuals/TYSA_Quick_Start_Guide.pdf successfully!')
