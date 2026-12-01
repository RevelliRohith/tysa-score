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

pdf_path = os.path.abspath('docs/pdf_manuals/TYSA_Complete_Software_User_Manual.pdf')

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
            if self._pageNumber > 1: # Suppress headers/footers on cover page
                self.draw_page_decorations(num_pages)
            super().showPage()
        super().save()

    def draw_page_decorations(self, page_count):
        self.saveState()
        self.setFont('Helvetica-Bold', 7.5)
        self.setFillColor(colors.HexColor('#0F766E'))
        self.drawString(36, 812, 'TYSA YOGASANA CHAMPIONSHIP MANAGEMENT SYSTEM')
        self.setFont('Helvetica', 7.5)
        self.setFillColor(colors.HexColor('#64748B'))
        self.drawRightString(559, 812, 'COMPLETE SOFTWARE USER MANUAL & FIELD OPERATIONAL HANDBOOK')
        self.setStrokeColor(colors.HexColor('#CBD5E1'))
        self.setLineWidth(0.5)
        self.line(36, 805, 559, 805)

        # Footer
        self.line(36, 42, 559, 42)
        self.setFont('Helvetica-Bold', 7.5)
        self.setFillColor(colors.HexColor('#0F766E'))
        self.drawString(36, 30, 'TELANGANA YOGASANA SPORTS ASSOCIATION (TYSA)')
        self.setFont('Helvetica', 7.5)
        self.setFillColor(colors.HexColor('#64748B'))
        self.drawString(245, 30, '— Certified COP 2025-2026. Official System Documentation.')
        page_text = f'Page {self._pageNumber} of {page_count}'
        self.drawRightString(559, 30, page_text)
        self.restoreState()

doc = SimpleDocTemplate(
    pdf_path,
    pagesize=A4,
    leftMargin=36,
    rightMargin=36,
    topMargin=46,
    bottomMargin=50
)

styles = getSampleStyleSheet()

cover_title = ParagraphStyle('CoverTitle', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=26, leading=30, textColor=colors.HexColor('#0F172A'), alignment=1)
cover_sub = ParagraphStyle('CoverSub', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=14, leading=18, textColor=colors.HexColor('#0F766E'), alignment=1)
cover_meta = ParagraphStyle('CoverMeta', parent=styles['Normal'], fontName='Helvetica', fontSize=10, leading=14, textColor=colors.HexColor('#475569'), alignment=1)

h1_style = ParagraphStyle('H1', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=13, leading=17, textColor=colors.HexColor('#0F766E'), spaceBefore=10, spaceAfter=4, keepWithNext=True)
h2_style = ParagraphStyle('H2', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=10, leading=14, textColor=colors.HexColor('#0284C7'), spaceBefore=6, spaceAfter=2, keepWithNext=True)
p_style = ParagraphStyle('Body', parent=styles['Normal'], fontName='Helvetica', fontSize=8, leading=11.5, textColor=colors.HexColor('#334155'))
p_bold = ParagraphStyle('BodyB', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=8, leading=11.5, textColor=colors.HexColor('#0F172A'))
bullet_style = ParagraphStyle('Bul', parent=p_style, leftIndent=12, bulletIndent=4)

th_style = ParagraphStyle('TH', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7.5, leading=9.5, textColor=colors.white, alignment=1)
td_style = ParagraphStyle('TD', parent=styles['Normal'], fontName='Helvetica', fontSize=7.2, leading=9.5, textColor=colors.HexColor('#334155'))
td_bold_style = ParagraphStyle('TDB', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7.2, leading=9.5, textColor=colors.HexColor('#0F172A'))
td_code_style = ParagraphStyle('TDC', parent=styles['Normal'], fontName='Courier-Bold', fontSize=7.2, leading=9, textColor=colors.HexColor('#1E293B'))
td_pwd_style = ParagraphStyle('TDP', parent=styles['Normal'], fontName='Courier-Bold', fontSize=7.2, leading=9, textColor=colors.HexColor('#B91C1C'))

def get_screenshot(name, caption, w=440, h=175):
    p = os.path.abspath(os.path.join('docs/screenshots', name))
    if not os.path.exists(p):
        p = os.path.abspath(os.path.join('docs/screenshots_fresh', name))
    if os.path.exists(p):
        return [
            Spacer(1, 4),
            Table([[Image(p, width=w, height=h)]], colWidths=[523], style=[('ALIGN', (0,0), (-1,-1), 'CENTER')]),
            Spacer(1, 2),
            Paragraph(f'<b>Figure:</b> <i>{caption}</i>', ParagraphStyle('Cap', parent=p_style, fontSize=7.2, leading=9, alignment=1, textColor=colors.HexColor('#64748B'))),
            Spacer(1, 5)
        ]
    return [Spacer(1, 4)]

story = []

# =========================================================================
# COVER PAGE
# =========================================================================
story.append(Spacer(1, 40))
story.append(Paragraph('TELANGANA YOGASANA SPORTS ASSOCIATION (TYSA)', cover_sub))
story.append(Spacer(1, 15))
story.append(Paragraph('TYSA YOGASANA CHAMPIONSHIP<br/>MANAGEMENT SYSTEM', cover_title))
story.append(Spacer(1, 15))
story.append(Paragraph('Complete Software User Manual & Technical Operational Handbook', ParagraphStyle('CoverDoc', parent=cover_sub, fontSize=12, textColor=colors.HexColor('#0284C7'))))
story.append(Spacer(1, 25))

# Decorative Badge Table
cover_box = [
    [Paragraph('<b>SOFTWARE EDITION:</b> Enterprise Tournament Edition 2026<br/>'
               '<b>REGULATORY COMPLIANCE:</b> Yogasana Bharat Code of Points (COP 2025–2026)<br/>'
               '<b>DEPLOYMENT TARGET:</b> State & District Championships | Localhost Port 8027<br/>'
               '<b>DOCUMENT CLASSIFICATION:</b> Official Operations Handbook (All Roles Covered)', p_style)]
]
t_cbox = Table(cover_box, colWidths=[460])
t_cbox.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#F8FAFC')),
    ('BOX', (0,0), (-1,-1), 1, colors.HexColor('#0F766E')),
    ('PADDING', (0,0), (-1,-1), 12),
]))
story.append(t_cbox)

story.append(Spacer(1, 120))
story.append(Paragraph('<b>Published by Technical Documentation & QA Directorate</b><br/>'
                       'Telangana Yogasana Sports Association<br/>'
                       'Document Reference: TYSA-MAN-2026-V1.0 | Released: December 2026', cover_meta))
story.append(PageBreak())

# =========================================================================
# TABLE OF CONTENTS & QUICK SUMMARY
# =========================================================================
story.append(Paragraph('Table of Contents', h1_style))
toc_data = [
    [Paragraph('<b>Section</b>', th_style), Paragraph('<b>Title & Core Content</b>', th_style), Paragraph('<b>Target Roles</b>', th_style)],
    [Paragraph('Section 1', td_bold_style), Paragraph('System Overview, Architecture & First-Time Setup', td_style), Paragraph('All Users / Tech Team', td_style)],
    [Paragraph('Section 2', td_bold_style), Paragraph('User Roles, Permissions & Verified Login Directory', td_style), Paragraph('All Officials / Admins', td_style)],
    [Paragraph('Section 3', td_bold_style), Paragraph('End-to-End Championship Lifecycle Workflow (Steps 1–10)', td_style), Paragraph('CD / Secretariat / Desk', td_style)],
    [Paragraph('Section 4', td_bold_style), Paragraph('Athlete Registration, Keys & Syllabus Selection', td_style), Paragraph('Athletes / Coaches', td_style)],
    [Paragraph('Section 5', td_bold_style), Paragraph('District Secretary Approval & Venue Desk Clearance', td_style), Paragraph('District Admins / Desk', td_style)],
    [Paragraph('Section 6', td_bold_style), Paragraph('Competition Director Draw, Master Roll & ID Cards', td_style), Paragraph('CD / Admin', td_style)],
    [Paragraph('Section 7', td_bold_style), Paragraph('Stage Manager Operations & Batch Push Control', td_style), Paragraph('Stage Managers', td_style)],
    [Paragraph('Section 8', td_bold_style), Paragraph('Live Scoring Consoles & Official COP Rules (All 4 Events)', td_style), Paragraph('Judges / Evaluators / Time', td_style)],
    [Paragraph('Section 9', td_bold_style), Paragraph('Chief Judge Audit & CD Performance Finalization', td_style), Paragraph('Chief Judges / CD', td_style)],
    [Paragraph('Section 10', td_bold_style), Paragraph('Appeals, Jury Verdicts & Post-Submission Corrections', td_style), Paragraph('Jury / CD / Coaches', td_style)],
    [Paragraph('Section 11', td_bold_style), Paragraph('Results, Scoreboards, Trophies & QR-Certificates', td_style), Paragraph('Announcers / Public', td_style)],
    [Paragraph('Section 12', td_bold_style), Paragraph('System Troubleshooting & Operational FAQ Guide', td_style), Paragraph('All Users / Support', td_style)],
]
t_toc = Table(toc_data, colWidths=[65, 340, 118])
t_toc.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0F766E')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('PADDING', (0,0), (-1,-1), 4),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_toc)
story.append(Spacer(1, 10))

# =========================================================================
# SECTION 1: SYSTEM OVERVIEW & FIRST-TIME SETUP
# =========================================================================
story.append(Paragraph('1. System Requirements & First-Time Setup', h1_style))
story.append(Paragraph(
    'The TYSA Yogasana Championship Management Software is a unified, real-time sports administration platform built to govern '
    'district, state, and national championships in strict compliance with the <b>Yogasana Bharat Code of Points (COP 2025–2026)</b>. '
    'The application executes locally on <b>http://127.0.0.1:8027/</b>.', p_style
))
story.append(Paragraph('<b>Hardware & Client Requirements:</b>', h2_style))
story.append(Paragraph('&bull; <b>Supported Web Browsers:</b> Google Chrome (v110+), Mozilla Firefox (v115+), Microsoft Edge (v110+), Safari (v16+). Chromium-based browsers are recommended for scoring tablets.', bullet_style))
story.append(Paragraph('&bull; <b>Client Devices:</b> Desktop PCs / Laptops for Administration, CD, Venue Desk, and Stage Managers; 10-inch or larger Android / iPad tablets for Judges, Timekeepers, and Evaluators.', bullet_style))
story.append(Paragraph('&bull; <b>Network Configuration:</b> High-speed Local Area Network (LAN) or dedicated venue Wi-Fi router. All devices must connect to the same subnet as the host machine.', bullet_style))
story.append(Paragraph('&bull; <b>Initial Access Procedure:</b> Open browser and navigate to <code>http://&lt;HOST_IP&gt;:8027/accounts/login/</code>. Enter your authorized role credentials.', bullet_style))
story.extend(get_screenshot('01_Login.png', 'Central Login Screen for All Official Roles (/accounts/login/)', 430, 160))

story.append(PageBreak())

# =========================================================================
# SECTION 2: USER ROLES & VERIFIED LOGIN CREDENTIALS
# =========================================================================
story.append(Paragraph('2. User Roles, Access Matrix & Verified Seeded Credentials', h1_style))
story.append(Paragraph(
    'The system implements strict Role-Based Access Control (RBAC). The table below lists all verified operational roles, '
    'their assigned credentials, dashboards, and operational scopes.', p_style
))

roles_data = [
    [Paragraph('Role', th_style), Paragraph('Official Email', th_style), Paragraph('Default Password', th_style), Paragraph('Primary Dashboard', th_style), Paragraph('Operational Authority', th_style)],
    [Paragraph('System Admin', td_bold_style), Paragraph('admin@tysa.org', td_code_style), Paragraph('Admin set', td_pwd_style), Paragraph('/dashboard/', td_style), Paragraph('Root access, user management, championship setup', td_style)],
    [Paragraph('Competition Director', td_bold_style), Paragraph('cd@tysa.org', td_code_style), Paragraph('cd123', td_pwd_style), Paragraph('/cd/dashboard/', td_style), Paragraph('Draw generation, master roll lock, corrections, final sign-off', td_style)],
    [Paragraph('Venue Desk', td_bold_style), Paragraph('venue@tysa.org', td_code_style), Paragraph('venue123', td_pwd_style), Paragraph('/venue/verification/', td_style), Paragraph('Aadhaar verification, document clearance, desk check-in', td_style)],
    [Paragraph('District Secretary', td_bold_style), Paragraph('&lt;dist&gt;.admin@tysa.org', td_code_style), Paragraph('district123', td_pwd_style), Paragraph('/district/approvals/', td_style), Paragraph('Approval & rejection of home district athlete entries', td_style)],
    [Paragraph('Stage Manager', td_bold_style), Paragraph('stage.trad.m@tysa.org', td_code_style), Paragraph('stage123', td_pwd_style), Paragraph('/competition/stage/', td_style), Paragraph('Competitor roll-call, holding area, mat push to judges', td_style)],
    [Paragraph('Chief Judge', td_bold_style), Paragraph('chief.trad.m@tysa.org', td_code_style), Paragraph('chief123', td_pwd_style), Paragraph('/scoring/chief-judge/', td_style), Paragraph('Score audit, variance review, penalty incident approval', td_style)],
    [Paragraph('Difficulty Judge (D1-D4)', td_bold_style), Paragraph('d1@tysa.org', td_code_style), Paragraph('judge123', td_pwd_style), Paragraph('/scoring/traditional-d/', td_style), Paragraph('Asana posture (max 6.0) & stability (max 2.0) evaluation', td_style)],
    [Paragraph('Timekeeper', td_bold_style), Paragraph('time@tysa.org', td_code_style), Paragraph('judge123', td_pwd_style), Paragraph('/scoring/traditional-time/', td_style), Paragraph('Stopwatch hold duration measurement (5s to 15s rules)', td_style)],
    [Paragraph('Evaluator / Camera', td_bold_style), Paragraph('evaluator@tysa.org', td_code_style), Paragraph('judge123', td_pwd_style), Paragraph('/scoring/evaluator/', td_style), Paragraph('Asana validity, sequence skipping, body touch violations', td_style)],
    [Paragraph('Artistry Judge', td_bold_style), Paragraph('artistry@tysa.org', td_code_style), Paragraph('judge123', td_pwd_style), Paragraph('/scoring/artistry/', td_style), Paragraph('Musical synchronization, transitions & stage choreography', td_style)],
    [Paragraph('Jury Official', td_bold_style), Paragraph('jury@tysa.org', td_code_style), Paragraph('judge123', td_pwd_style), Paragraph('/jury/', td_style), Paragraph('Protest deliberations, video review, final verdict binding', td_style)],
]
t_roles = Table(roles_data, colWidths=[80, 115, 60, 105, 163])
t_roles.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0F766E')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('PADDING', (0,0), (-1,-1), 3),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_roles)
story.extend(get_screenshot('02_Admin_Dashboard.png', 'Administrative Central Hub with Navigation Menus', 430, 160))

story.append(PageBreak())

# =========================================================================
# SECTION 3 & 4: REGISTRATION WORKFLOW & ATHLETE MANAGEMENT
# =========================================================================
story.append(Paragraph('3. Athlete Registration, Permanent Keys & Syllabus Declaration', h1_style))
story.append(Paragraph(
    'Individual athlete registration is publicly accessible at <b>/register/athlete/step-1/</b> without logging in. '
    'The registration process consists of five systematic steps:', p_style
))
story.append(Paragraph('&bull; <b>Step 1 – Personal Details & Proofs:</b> Full Name, DOB, Gender, District, Mobile, Email, Aadhaar Number, Photo and Age Proof upload.', bullet_style))
story.append(Paragraph('&bull; <b>Step 2 – Event Category Selection:</b> Select eligible disciplines (Traditional, Artistic Single, Artistic Pair, Rhythmic Pair). For Pair events, assign partner athlete from the same district (mixed-gender pairs strictly prohibited).', bullet_style))
story.append(Paragraph('&bull; <b>Step 3 – Asana Syllabus Declaration:</b> Select 7 asanas (Traditional) or 10 asanas (Artistic/Rhythmic) from the official visual catalogue with automatic Base Value (BV) assignment.', bullet_style))
story.append(Paragraph('&bull; <b>Step 4 – Preview & Review:</b> Verify sequence ordering, codes, and base value sums before final submission.', bullet_style))
story.append(Paragraph('&bull; <b>Step 5 – Permanent Key Generation:</b> Generates permanent athlete key (e.g., <code>TYSA-2026-ATH-0894</code>). Returning athletes can retrieve records at <b>/register/athlete/returning/</b>.', bullet_style))
story.extend(get_screenshot('05_Athlete_Personal_Details.png', 'Athlete Registration Step 1: Identity & Profile Details', 430, 165))
story.extend(get_screenshot('07_Unrestricted_Asana_Selection.png', 'Asana Declaration Step 3: Interactive Visual Syllabus Selection', 430, 165))

story.append(PageBreak())

# =========================================================================
# SECTION 5 & 6: APPROVALS, DRAWS & MASTER ROLL
# =========================================================================
story.append(Paragraph('4. District Approvals, Venue Clearance & CD District Draw', h1_style))
story.append(Paragraph(
    'Following registration, entries undergo a two-tier verification workflow before entering the competition draw:', p_style
))
story.append(Paragraph('<b>A. District Secretary Approval (/district/approvals/):</b>', h2_style))
story.append(Paragraph(
    'District secretaries log in to review entries submitted from their district. They inspect athlete details, age proofs, and syllabus declarations. '
    'Clicking <b>Approve</b> advances the entry to the Venue Desk. Clicking <b>Reject</b> requires entering a mandatory audit justification.', p_style
))
story.extend(get_screenshot('12_District_Athlete_Approval.png', 'District Secretary Approval Console with Scoped Entry Inspection', 430, 155))

story.append(Paragraph('<b>B. Venue Clearance Desk (/venue/verification/):</b>', h2_style))
story.append(Paragraph(
    'Venue officials verify original identity documents, check payment status, and mark athletes as <b>Cleared / Verified</b>. '
    'Only venue-verified athletes become eligible for the Competition Director’s draw.', p_style
))
story.extend(get_screenshot('13_Venue_Verification.png', 'Venue Desk Document Clearance and Physical Check-In', 430, 155))

story.append(PageBreak())

# =========================================================================
# SECTION 6 CONTINUED: CD DRAW, MASTER ROLL & PANELS
# =========================================================================
story.append(Paragraph('5. CD District Draw, Master Roll & Judge Panel Assignments', h1_style))
story.append(Paragraph(
    'The Competition Director (CD) operates the district draw engine at <b>/competition/draw/</b>:', p_style
))
story.append(Paragraph('&bull; <b>Balanced District Dispersion:</b> Automatically interleaves athletes from different districts to ensure fair competitive spacing.', bullet_style))
story.append(Paragraph('&bull; <b>Chest Number Generation:</b> Allocates sequential chest numbers (e.g., <code>CH-101</code>, <code>CH-102</code>). For pairs, individual chest numbers are linked under a unified entry.', bullet_style))
story.append(Paragraph('&bull; <b>Master Roll Generation (/competition/master-roll/):</b> Compiles official event rolls with printable stationery headers and status tracking.', bullet_style))
story.extend(get_screenshot('14_District_Draw_and_Master_Roll.png', 'Competition Director District Draw & Master Roll Finalization', 430, 165))

story.append(Paragraph('<b>Judge Panel Assignments (/competition/panels/):</b>', h2_style))
story.append(Paragraph(
    'Multi-judge panels are assigned per stage. A valid panel consists of: Difficulty Judges D1, D2, D3, D4; Timekeeper; Evaluator; '
    'Artistry Judges (for music events); and Chief Judge. Incomplete panels are blocked from stage activation.', p_style
))
story.extend(get_screenshot('15_CD_Judge_Panel_Assignment.png', 'Multi-Seat Judge Panel Assignment Matrix', 430, 165))

story.append(PageBreak())

# =========================================================================
# SECTION 7: STAGE MANAGER OPERATIONS
# =========================================================================
story.append(Paragraph('6. Stage Manager Operations & Batch Push Control', h1_style))
story.append(Paragraph(
    'The Stage Manager console at <b>/competition/stage/</b> governs physical arena flow and judge console synchronization:', p_style
))
story.append(Paragraph('&bull; <b>Competitor Roll-Call:</b> Mark athletes in the holding area as <b>Present</b>, <b>Absent</b>, or <b>On Hold</b>.', bullet_style))
story.append(Paragraph('&bull; <b>Push Batch to Judges:</b> Simultaneously activates the current competitor batch across all assigned judging tablets (D-Judges, Timekeeper, Evaluator, and Chief Judge).', bullet_style))
story.append(Paragraph('&bull; <b>Dual-Player Visibility:</b> In Artistic and Rhythmic Pair events, both athlete names and chest numbers are clearly displayed.', bullet_style))
story.extend(get_screenshot('16_Stage_Manager.png', 'Stage Manager Live Console with Competitor Queue & Push Controls', 430, 185))

story.append(Spacer(1, 8))
story.append(Paragraph('<b>Stage Manager Action Reference:</b>', h2_style))
sm_action_data = [
    [Paragraph('Action Button', th_style), Paragraph('System Behavior', th_style), Paragraph('Operational Condition', th_style)],
    [Paragraph('Mark Present', td_bold_style), Paragraph('Changes competitor status to PRESENT; enables batch queuing.', td_style), Paragraph('Athlete verified in holding area.', td_style)],
    [Paragraph('Push Batch', td_bold_style), Paragraph('Broadcasts competitor cards to all judging station tablets.', td_style), Paragraph('Judges ready & mat clear.', td_style)],
    [Paragraph('Hold Competitor', td_bold_style), Paragraph('Temporarily bypasses competitor without disqualifying.', td_style), Paragraph('Costume adjustment or medical check.', td_style)],
    [Paragraph('Mark Absent', td_bold_style), Paragraph('Marks competitor as ABSENT; advances queue automatically.', td_style), Paragraph('Competitor fails to report after 3 calls.', td_style)],
]
t_sma = Table(sm_action_data, colWidths=[110, 260, 153])
t_sma.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0284C7')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('PADDING', (0,0), (-1,-1), 3.5),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_sma)

story.append(PageBreak())

# =========================================================================
# SECTION 8: EVENT-WISE SCORING CONSOLES
# =========================================================================
story.append(Paragraph('7. Event-Wise Scoring Consoles & Official COP Rules', h1_style))
story.append(Paragraph(
    'Scoring consoles enforce pure blind evaluation (chest number only, no athlete names or district exposed to judges). '
    'Scores auto-save in real time via debounced AJAX without full page reloads.', p_style
))

story.append(Paragraph('<b>A. Traditional Yogasana D-Judge Console (/scoring/traditional-d/):</b>', h2_style))
story.append(Paragraph(
    'Evaluates 7 asanas (compulsory followed by optional). Inputs: <b>Posture</b> (Max 6.00, snap 0.25), <b>Stability</b> (Max 2.00, snap 0.25). '
    'Timing contribution is read-only from Timekeeper. Formula: <code>Item Score = (Posture + Stability + Timing) &times; BV</code>.', p_style
))
story.extend(get_screenshot('17_Traditional_D_Judge.png', 'Traditional D-Judge Scoring Console with 0.25 Point Snapping', 430, 160))

story.append(Paragraph('<b>B. Traditional Timekeeper Console (/scoring/traditional-time/):</b>', h2_style))
story.append(Paragraph(
    'Features synchronized dual stopwatches measuring holding duration. Mandatory hold: minimum 5.00 seconds. '
    'Conversion: &lt;5s = 0.00 | 5-6.99s = 0.50 | 7-9.99s = 1.00 | 10-14.99s = 1.50 | 15s+ = 2.00 marks.', p_style
))
story.extend(get_screenshot('33_Traditional_Time_Judge.png', 'Traditional Timekeeper Console with Hold Duration Capture', 430, 160))

story.append(PageBreak())

# =========================================================================
# SECTION 8 CONTINUED: PAIR SCORING CONSOLES
# =========================================================================
story.append(Paragraph('8. Artistic Pair & Rhythmic Pair Scoring Consoles', h1_style))

story.append(Paragraph('<b>A. Artistic Pair D-Judge Console (/scoring/artistic-pair-d/):</b>', h2_style))
story.append(Paragraph(
    'Features sticky top navigation for all 10 sequence items with instant tab switching. '
    'Inputs: <b>Player 1 Execution</b> (Max 10.00), <b>Player 2 Execution</b> (Max 10.00), and <b>Formation Execution</b> (Max 10.00).<br/>'
    'Official Formula: <code>Item Score = [ ((Player 1 + Player 2) / 2) + Formation ] / 2</code>.<br/>'
    'Total routine time: 150–180 seconds. Minimum hold: 5 seconds. Selecting identical asanas for both players triggers a COP penalty.', p_style
))
story.extend(get_screenshot('19_Artistic_Pair_D_Judge.png', 'Artistic Pair D-Judge Console with 10-Asana Navigation Bar', 430, 160))

story.append(Paragraph('<b>B. Rhythmic Pair D-Judge Console (/scoring/rhythmic-pair-d/):</b>', h2_style))
story.append(Paragraph(
    'Evaluates 10 shared identical asanas performed in complete synchronization with music. '
    'Formula: <code>Item Score = [ (Player 1 + Player 2) / 2 ] &times; Shared BV</code>.<br/>'
    'Body contact is strictly prohibited. Any physical touch incident creates a single COP deduction recorded by the Evaluator.', p_style
))
story.extend(get_screenshot('20_Rhythmic_Pair_D_Judge.png', 'Rhythmic Pair D-Judge Scoring Console', 430, 160))

story.append(PageBreak())

# =========================================================================
# SECTION 9: CHIEF JUDGE & COMPETITION DIRECTOR AUDIT
# =========================================================================
story.append(Paragraph('9. Chief Judge Audit & CD Performance Finalization', h1_style))

story.append(Paragraph('<b>Chief Judge Review Console (/scoring/chief-judge/):</b>', h2_style))
story.append(Paragraph(
    'The Chief Judge monitors incoming marks from all judges in real time. '
    'The system automatically flags score variance exceeding COP tolerance (&gt; 1.50 marks). '
    'The Chief Judge reviews, confirms, or dismisses Evaluator penalty incidents (sequence skipping, dress code) before authorizing batch submission.', p_style
))
story.extend(get_screenshot('24_Chief_Judge_Review.png', 'Chief Judge Real-Time Score Audit & Penalty Approval Console', 430, 160))

story.append(Paragraph('<b>Competition Director Live Finalization (/cd/dashboard/):</b>', h2_style))
story.append(Paragraph(
    'The CD reviews the final calculated score (applying trimmed mean / dropping high-low among 4 D-judges). '
    'Clicking <b>Finalize Performance</b> locks the score permanently and broadcasts it to the scoreboard and public screens.', p_style
))
story.extend(get_screenshot('26_CD_Correction_and_Finalisation.png', 'Competition Director Final Score Validation & Publishing', 430, 160))

story.append(PageBreak())

# =========================================================================
# SECTION 10 & 11: RESULTS, CERTIFICATES & TROPHIES
# =========================================================================
story.append(Paragraph('10. Live Display, Scoreboard, Certificates & Reports', h1_style))

story.append(Paragraph('<b>Public Live Display & Scoreboard (/display/live/ & /results/scoreboard/):</b>', h2_style))
story.append(Paragraph(
    'Renders full-screen real-time athlete graphics, declared asanas, live hold clocks, and verified final ranks for arena spectators.', p_style
))
story.extend(get_screenshot('27_Public_Live_Score_Display.png', 'Public Arena Live Score Display Screen', 430, 155))

story.append(Paragraph('<b>Certificates & Trophy Tallies (/certificates/generate/ & /reports/trophies/):</b>', h2_style))
story.append(Paragraph(
    'The system generates Merit and Participation certificates equipped with dynamic QR codes. '
    'Scanning the QR code verifies authenticity against the database. '
    'The Trophy module calculates overall team championships using the standard Olympic points matrix: Gold = 5 pts, Silver = 3 pts, Bronze = 1 pt.', p_style
))
story.extend(get_screenshot('28_Certificates_and_Printing.png', 'Dynamic QR-Code Certificate Generation & Template Manager', 430, 155))

story.append(PageBreak())

# =========================================================================
# SECTION 12: TROUBLESHOOTING GUIDE & FAQ
# =========================================================================
story.append(Paragraph('11. Troubleshooting Guide & Operational FAQ', h1_style))

faq_data = [
    [Paragraph('Issue / Symptom', th_style), Paragraph('Probable Cause', th_style), Paragraph('Step-by-Step Resolution', th_style), Paragraph('Responsible Admin', th_style)],
    
    [Paragraph('Cannot log in / Invalid credentials', td_bold_style),
     Paragraph('Incorrect password or mistyped email address.', td_style),
     Paragraph('Verify password against the Credential Directory (e.g. <code>cd123</code>, <code>stage123</code>). If forgotten, request reset at <b>/judges/credentials/</b>.', td_style),
     Paragraph('System Administrator', td_style)],
    
    [Paragraph('Athlete registration not visible to District', td_bold_style),
     Paragraph('Athlete selected a different district during registration Step 1.', td_style),
     Paragraph('System Admin opens <b>/athletes/</b> directory, inspects the registration, and updates the assigned district foreign key.', td_style),
     Paragraph('System Admin', td_style)],
    
    [Paragraph('Athlete missing from District Draw', td_bold_style),
     Paragraph('Entry has not received Venue Desk clearance status.', td_style),
     Paragraph('Open <b>/venue/verification/</b>, search athlete by Aadhaar or name, verify documents, and click <b>Clear / Verify</b>.', td_style),
     Paragraph('Venue Desk Official', td_style)],
    
    [Paragraph('Judge tablet shows "Waiting for Push"', td_bold_style),
     Paragraph('Stage Manager has not yet pushed the active competitor batch.', td_style),
     Paragraph('Stage Manager marks competitor as PRESENT at <b>/competition/stage/</b> and clicks <b>Push Batch to Judges</b>.', td_style),
     Paragraph('Stage Manager', td_style)],
    
    [Paragraph('Score entry error noticed after submission', td_bold_style),
     Paragraph('Judge mistyped posture or stability mark.', td_style),
     Paragraph('Judge notifies Chief Judge. CD opens <b>/cd/corrections/</b>, enters corrected score with audit remarks, and approves recalculation.', td_style),
     Paragraph('Competition Director', td_style)],
    
    [Paragraph('Public live display not updating', td_bold_style),
     Paragraph('Performance has been reviewed by Chief Judge but not finalized by CD.', td_style),
     Paragraph('Competition Director must click <b>Finalize Performance</b> on <b>/cd/dashboard/</b> to publish scores to public screens.', td_style),
     Paragraph('Competition Director', td_style)],
]

t_faq = Table(faq_data, colWidths=[105, 110, 208, 100])
t_faq.setStyle(TableStyle([
    ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0F766E')),
    ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#CBD5E1')),
    ('PADDING', (0,0), (-1,-1), 4),
    ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#F8FAFC')]),
]))
story.append(t_faq)

story.append(Spacer(1, 15))
story.append(Paragraph('Official System Support & Escalation Protocol', h1_style))
story.append(Paragraph(
    'For critical system issues during live championships, contact the central technical control room or email <code>admin@tysa.org</code>. '
    'All server operations, database commits, and audit transactions are backed up continuously under <code>db.sqlite3</code>.', p_style
))

doc.build(story, canvasmaker=NumberedCanvas)
print('Generated docs/pdf_manuals/TYSA_Complete_Software_User_Manual.pdf successfully!')
