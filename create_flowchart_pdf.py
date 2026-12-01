import os
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle, Paragraph
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

PAGE_W, PAGE_H = landscape(A4)  # 841.89 x 595.28 pt
OUTPUT_PATH = os.path.abspath('docs/pdf_manuals/TYSA_Software_Workflow_Flowchart.pdf')


# Theme Palette
PALETTE = {
    'action': (colors.HexColor('#F0FDFA'), colors.HexColor('#0F766E'), colors.HexColor('#0F172A'), colors.HexColor('#0F766E')),
    'warn': (colors.HexColor('#FFFBEB'), colors.HexColor('#D97706'), colors.HexColor('#0F172A'), colors.HexColor('#B45309')),
    'success': (colors.HexColor('#ECFDF5'), colors.HexColor('#059669'), colors.HexColor('#0F172A'), colors.HexColor('#047857')),
    'muted': (colors.HexColor('#F8FAFC'), colors.HexColor('#64748B'), colors.HexColor('#0F172A'), colors.HexColor('#475569')),
    'diamond': (colors.HexColor('#FEF3C7'), colors.HexColor('#D97706'), colors.HexColor('#78350F'), colors.HexColor('#B45309')),
}


def y_top(top_offset):
    """Convert top-down coordinate (0 at top of page) to ReportLab bottom-up y."""
    return PAGE_H - top_offset


def draw_chrome(c, page_num, total_pages, right_subtitle):
    c.saveState()
    # Top header
    c.setFont('Helvetica-Bold', 8.5)
    c.setFillColor(colors.HexColor('#0F766E'))
    c.drawString(30, PAGE_H - 24, 'TYSA YOGASANA CHAMPIONSHIP MANAGEMENT SOFTWARE')
    c.setFont('Helvetica-Bold', 8)
    c.setFillColor(colors.HexColor('#475569'))
    c.drawRightString(PAGE_W - 30, PAGE_H - 24, right_subtitle)
    c.setStrokeColor(colors.HexColor('#CBD5E1'))
    c.setLineWidth(0.7)
    c.line(30, PAGE_H - 32, PAGE_W - 30, PAGE_H - 32)

    # Bottom footer
    c.line(30, 34, PAGE_W - 30, 34)
    c.setFont('Helvetica-Bold', 7.5)
    c.setFillColor(colors.HexColor('#0F766E'))
    c.drawString(30, 20, 'TELANGANA YOGASANA SPORTS ASSOCIATION (TYSA)')
    c.setFont('Helvetica', 7.5)
    c.setFillColor(colors.HexColor('#64748B'))
    c.drawString(245, 20, '— Official Software Usage Flowchart (COP 2025-2026)')
    c.drawRightString(PAGE_W - 30, 20, f'Page {page_num} of {total_pages}')
    c.restoreState()


def draw_title_block(c, title, subtitle, legend=True):
    c.saveState()
    c.setFont('Helvetica-Bold', 14.5)
    c.setFillColor(colors.HexColor('#0F172A'))
    c.drawString(30, y_top(54), title)

    c.setFont('Helvetica', 8.5)
    c.setFillColor(colors.HexColor('#475569'))
    c.drawString(30, y_top(68), subtitle)

    if legend:
        items = [
            ('Core Action', colors.HexColor('#0F766E'), colors.HexColor('#F0FDFA')),
            ('Approval / Decision', colors.HexColor('#D97706'), colors.HexColor('#FFFBEB')),
            ('Locked / Published', colors.HexColor('#059669'), colors.HexColor('#ECFDF5')),
            ('Support / Pending', colors.HexColor('#64748B'), colors.HexColor('#F8FAFC')),
        ]
        lx = PAGE_W - 30
        for label, stroke, fill in reversed(items):
            tw = c.stringWidth(label, 'Helvetica', 7.5)
            lx -= (tw + 14)
            c.setFont('Helvetica', 7.5)
            c.setFillColor(colors.HexColor('#334155'))
            c.drawString(lx + 12, y_top(58), label)
            c.setFillColor(fill)
            c.setStrokeColor(stroke)
            c.setLineWidth(1)
            c.roundRect(lx, y_top(60), 9, 9, 2, stroke=1, fill=1)
            lx -= 12
    c.restoreState()


def draw_box(c, x, top_y, w, h, title, line1='', line2='', kind='action', radius=6):
    fill, stroke, title_col, sub_col = PALETTE[kind]
    rl_y = y_top(top_y + h)
    c.saveState()
    c.setFillColor(fill)
    c.setStrokeColor(stroke)
    c.setLineWidth(1.3)
    c.roundRect(x, rl_y, w, h, radius, stroke=1, fill=1)

    cx = x + w / 2.0
    if line1 and line2:
        c.setFont('Helvetica-Bold', 8.5)
        c.setFillColor(title_col)
        c.drawCentredString(cx, rl_y + h - 15, title)
        c.setFont('Helvetica-Bold', 7.2)
        c.setFillColor(sub_col)
        c.drawCentredString(cx, rl_y + h - 27, line1)
        c.setFont('Helvetica', 6.8)
        c.setFillColor(colors.HexColor('#475569'))
        c.drawCentredString(cx, rl_y + h - 38, line2)
    elif line1:
        c.setFont('Helvetica-Bold', 8.5)
        c.setFillColor(title_col)
        c.drawCentredString(cx, rl_y + h / 2.0 + 3, title)
        c.setFont('Helvetica', 7.2)
        c.setFillColor(sub_col)
        c.drawCentredString(cx, rl_y + h / 2.0 - 9, line1)
    else:
        c.setFont('Helvetica-Bold', 8.5)
        c.setFillColor(title_col)
        c.drawCentredString(cx, rl_y + h / 2.0 - 3, title)
    c.restoreState()


def draw_diamond(c, cx, top_cy, rx, ry, title, sub=''):
    fill, stroke, title_col, sub_col = PALETTE['diamond']
    cy = y_top(top_cy)
    c.saveState()
    p = c.beginPath()
    p.moveTo(cx, cy + ry)
    p.lineTo(cx + rx, cy)
    p.lineTo(cx, cy - ry)
    p.lineTo(cx - rx, cy)
    p.close()
    c.setFillColor(fill)
    c.setStrokeColor(stroke)
    c.setLineWidth(1.3)
    c.drawPath(p, stroke=1, fill=1)

    c.setFont('Helvetica-Bold', 8)
    c.setFillColor(title_col)
    if sub:
        c.drawCentredString(cx, cy + 2, title)
        c.setFont('Helvetica', 6.8)
        c.setFillColor(sub_col)
        c.drawCentredString(cx, cy - 8, sub)
    else:
        c.drawCentredString(cx, cy - 3, title)
    c.restoreState()


def draw_arrow(c, pts_top, color_hex='#64748B', dashed=False, arrow_end=True, label='', lx=0, ly=0):
    """pts_top: list of (x, top_y) tuples."""
    c.saveState()
    col = colors.HexColor(color_hex)
    c.setStrokeColor(col)
    c.setFillColor(col)
    c.setLineWidth(1.2)
    if dashed:
        c.setDash(4, 3)

    rl_pts = [(x, y_top(ty)) for x, ty in pts_top]
    p = c.beginPath()
    p.moveTo(rl_pts[0][0], rl_pts[0][1])
    for x, y in rl_pts[1:]:
        p.lineTo(x, y)
    c.drawPath(p, stroke=1, fill=0)

    if arrow_end and len(rl_pts) >= 2:
        c.setDash()
        x1, y1 = rl_pts[-2]
        x2, y2 = rl_pts[-1]
        dx, dy = x2 - x1, y2 - y1
        length = (dx * dx + dy * dy) ** 0.5 or 1.0
        ux, uy = dx / length, dy / length
        px, py = -uy, ux
        size = 5.5
        half_w = 2.8
        head = c.beginPath()
        head.moveTo(x2, y2)
        head.lineTo(x2 - ux * size + px * half_w, y2 - uy * size + py * half_w)
        head.lineTo(x2 - ux * size - px * half_w, y2 - uy * size - py * half_w)
        head.close()
        c.drawPath(head, stroke=0, fill=1)

    if label:
        c.setFont('Helvetica-Bold', 7)
        c.drawCentredString(lx, y_top(ly), label)
    c.restoreState()


def draw_table(c, data, col_widths, x, top_y, bg_header='#0F766E'):
    t = Table(data, colWidths=col_widths)
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(bg_header)),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 7.5),
        ('GRID', (0, 0), (-1, -1), 0.45, colors.HexColor('#CBD5E1')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 3.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3.5),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
    ]))
    w, h = t.wrap(PAGE_W - 60, PAGE_H)
    t.drawOn(c, x, y_top(top_y + h))
    return h


def build_page_1(c):
    draw_chrome(c, 1, 3, 'FLOWCHART 1 OF 3 — END-TO-END CHAMPIONSHIP LIFECYCLE')
    draw_title_block(
        c,
        'End-to-End Software Usage Workflow',
        'Complete championship lifecycle from initial setup through athlete registration, verification, draw, live parallel scoring, review, and QR certificates.'
    )

    # Diagram container subtle border
    c.saveState()
    c.setFillColor(colors.HexColor('#FFFFFF'))
    c.setStrokeColor(colors.HexColor('#E2E8F0'))
    c.setLineWidth(0.8)
    c.roundRect(30, y_top(348), PAGE_W - 60, 268, 8, stroke=1, fill=1)
    c.restoreState()

    # Column header labels inside diagram
    cols = [
        (38, 138, 'PHASE 1: SETUP & ENTRY'),
        (198, 138, 'PHASE 2: VERIFY & DRAW'),
        (358, 142, 'PHASE 3: MAT SCORING'),
        (522, 138, 'PHASE 4: REVIEW & LOCK'),
        (682, 122, 'PHASE 5: OUTPUTS'),
    ]
    c.saveState()
    c.setFont('Helvetica-Bold', 7)
    c.setFillColor(colors.HexColor('#64748B'))
    for cx, cw, label in cols:
        c.drawCentredString(cx + cw / 2.0, y_top(93), label)
    c.restoreState()

    # Col 1: x=38, w=138
    draw_box(c, 38, 102, 138, 52, '1. Champ Setup', 'Admin / CD', '/championships/ & /catalogue/', 'action')
    draw_box(c, 38, 182, 138, 56, '2. Athlete Entry', 'Athletes / Coaches', '/register/athlete/step-1..5/', 'action')
    draw_box(c, 38, 266, 138, 56, '2b. Judge Setup', 'Judges & Admin', '/judges/apply/ & /credentials/', 'muted')

    # Col 2: x=198, w=138
    draw_box(c, 198, 102, 138, 54, '3. District Approval', 'District Secretary', '/district/approvals/', 'warn')
    draw_box(c, 198, 182, 138, 56, '4. Venue Verify', 'Venue Desk Staff', '/venue/verification/', 'warn')
    draw_box(c, 198, 266, 138, 56, '5. Draw & Chest No.', 'Competition Director', '/competition/draw/ & IDs', 'action')

    # Col 3: x=358, w=142
    draw_box(c, 358, 102, 142, 54, '6. Panel Assignment', 'Admin / CD', '/competition/panels/', 'action')
    draw_box(c, 358, 182, 142, 56, '7. Stage Batch Push', 'Stage Manager', '/competition/stage/', 'action')
    draw_box(c, 358, 266, 142, 56, '8. Parallel Scoring', 'D / Time / Eval / Artistry', '/scoring/* & /judges/portal/', 'action')

    # Col 4: x=522, w=138
    draw_box(c, 522, 102, 138, 54, '9. Chief Judge Review', 'Chief Judge', '/scoring/chief-judge/', 'warn')
    draw_diamond(c, 591, 210, 56, 27, 'Appeal / Fix?', 'Check Variance')
    draw_box(c, 522, 266, 138, 56, '10. CD Finalize', 'Competition Director', '/cd/dashboard/', 'success')

    # Col 5: x=682, w=122
    draw_box(c, 682, 102, 122, 54, 'Corrections / Jury', 'CD & Jury Panel', '/cd/corrections/ & /jury/', 'warn')
    draw_box(c, 682, 182, 122, 56, '11. Live Display', 'Public / Announcer', '/display/live/ & Scoreboard', 'success')
    draw_box(c, 682, 266, 122, 56, '12. QR Certs & Stats', 'Admin / CD', '/certificates/ & /reports/*', 'success')

    # Connectors (clean orthogonal lanes)
    draw_arrow(c, [(107, 154), (107, 182)], '#0F766E')
    draw_arrow(c, [(176, 210), (187, 210), (187, 129), (198, 129)], '#0F766E')
    draw_arrow(c, [(267, 156), (267, 182)], '#D97706')
    draw_arrow(c, [(267, 238), (267, 266)], '#D97706')
    # Draw -> Panels
    draw_arrow(c, [(336, 294), (345, 294), (345, 122), (358, 122)], '#0F766E')
    # Judge setup -> Panels (dashed along bottom)
    draw_arrow(c, [(176, 294), (187, 294), (187, 336), (351, 336), (351, 138), (358, 138)], '#64748B', dashed=True)
    # Col 3 vertical
    draw_arrow(c, [(429, 156), (429, 182)], '#0F766E')
    draw_arrow(c, [(429, 238), (429, 266)], '#0F766E')
    # Desks -> Chief
    draw_arrow(c, [(500, 294), (511, 294), (511, 129), (522, 129)], '#0F766E')
    # Chief -> Diamond
    draw_arrow(c, [(591, 156), (591, 183)], '#D97706')
    # Diamond -> CD Finalize
    draw_arrow(c, [(591, 237), (591, 266)], '#059669', label='OK', lx=602, ly=253)
    # Diamond -> Corrections/Jury
    draw_arrow(c, [(647, 210), (666, 210), (666, 122), (682, 122)], '#D97706', label='Issue', lx=657, ly=204)
    # Corrections -> CD Finalize
    draw_arrow(c, [(682, 140), (675, 140), (675, 284), (660, 284)], '#D97706', dashed=True)
    # CD Finalize -> Live
    draw_arrow(c, [(660, 302), (671, 302), (671, 210), (682, 210)], '#059669')
    # Live -> Certs
    draw_arrow(c, [(743, 238), (743, 266)], '#059669')

    # Bottom Summary Table
    styles = getSampleStyleSheet()
    p_cell = ParagraphStyle('cell', parent=styles['Normal'], fontName='Helvetica', fontSize=7.2, leading=9.5, textColor=colors.HexColor('#334155'))
    p_bold = ParagraphStyle('cellb', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7.2, leading=9.5, textColor=colors.HexColor('#0F172A'))

    rows = [
        ['Phase', 'Primary Actors', 'Key Software Modules & Routes', 'Completion Gate / Output'],
        [Paragraph('Pre-Event Setup', p_bold), Paragraph('Admin, CD, Athletes, Coaches', p_cell),
         Paragraph('/championships/, /catalogue/, /register/athlete/step-1..5/, /judges/apply/', p_cell),
         Paragraph('Permanent Athlete Key issued; Judge accounts approved & credentials delivered.', p_cell)],
        [Paragraph('Eligibility & Draw', p_bold), Paragraph('District User, Venue Desk, CD', p_cell),
         Paragraph('/district/approvals/, /venue/verification/, /competition/draw/, /competition/master-roll/', p_cell),
         Paragraph('Documents + payment cleared; balanced draw locked; Chest Numbers & QR ID cards printed.', p_cell)],
        [Paragraph('Mat Execution', p_bold), Paragraph('Stage Manager, D/Time/Eval/Artistry', p_cell),
         Paragraph('/competition/panels/, /competition/stage/, /judges/portal/, /scoring/*-d/', p_cell),
         Paragraph('Batch pushed live; blank inputs scored in 0.25 increments; Evaluator & Time logs locked.', p_cell)],
        [Paragraph('Sign-Off & Output', p_bold), Paragraph('Chief Judge, CD, Jury, Public', p_cell),
         Paragraph('/scoring/chief-judge/, /cd/dashboard/, /appeals/, /display/live/, /certificates/generate/', p_cell),
         Paragraph('Trimmed mean verified; appeals resolved; QF->SF->F qualifiers advanced; QR certificates issued.', p_cell)],
    ]
    draw_table(c, rows, [95, 145, 290, 251.89], 30, 358)
    c.showPage()


def build_page_2(c):
    draw_chrome(c, 2, 3, 'FLOWCHART 2 OF 3 — AUTHENTICATION & ROLE-BASED WORKSPACE ROUTING')
    draw_title_block(
        c,
        'Login, Permissions & Role Workspace Flow',
        'How TYSA Score authenticates users via /accounts/login/ and routes each staff member or judge strictly to their authorized championship and panel.'
    )

    c.saveState()
    c.setFillColor(colors.HexColor('#FFFFFF'))
    c.setStrokeColor(colors.HexColor('#E2E8F0'))
    c.setLineWidth(0.8)
    c.roundRect(30, y_top(352), PAGE_W - 60, 272, 8, stroke=1, fill=1)
    c.restoreState()

    # Left: Login & Decision
    draw_box(c, 44, 165, 128, 60, 'User Login', 'Email & Password', '/accounts/login/', 'action')
    draw_diamond(c, 256, 195, 56, 30, 'Single Role?', 'Check ScopedRoles')
    draw_box(c, 194, 272, 124, 52, 'Role / Champ Switcher', 'Select Active Workspace', '/accounts/role-select/', 'warn')

    # Right: 8 Role Workspaces (2 columns x 4 rows)
    # Col A: x=364, w=206; Col B: x=594, w=206
    draw_box(c, 364, 96, 206, 52, 'System Admin', 'Global All-Module Access', '/dashboard/ & /settings/', 'action')
    draw_box(c, 364, 160, 206, 52, 'Competition Director (CD)', 'Draw, Panels, Corrections, Lock', '/cd/dashboard/', 'action')
    draw_box(c, 364, 224, 206, 52, 'District Secretary', 'Own-District Entry Approval', '/district/approvals/', 'warn')
    draw_box(c, 364, 288, 206, 52, 'Venue Verification Desk', 'Original Aadhaar & Payment', '/venue/verification/', 'warn')

    draw_box(c, 594, 96, 206, 52, 'Stage Manager / Announcer', 'Batch Push, Hold/Stop Mat', '/competition/stage/', 'action')
    draw_box(c, 594, 160, 206, 52, 'Panel Judges & Chief Judge', 'D1-D5, Time, Eval, Artistry, Chief', '/judges/portal/ -> /scoring/*', 'success')
    draw_box(c, 594, 224, 206, 52, 'Jury of Appeal', 'Review Protests & Rulings', '/jury/ & /appeals/', 'warn')
    draw_box(c, 594, 288, 206, 52, 'Unassigned / Pending Judge', 'Profile & Status Only (No Scoring)', '/accounts/no-role/ | /judges/portal/', 'muted')

    # Arrows
    draw_arrow(c, [(172, 195), (200, 195)], '#0F766E')
    draw_arrow(c, [(256, 225), (256, 272)], '#D97706', label='Multi', lx=272, ly=249)
    # Bus at x=340
    draw_arrow(c, [(312, 195), (340, 195)], '#0F766E', arrow_end=False)
    draw_arrow(c, [(318, 298), (340, 298)], '#D97706', arrow_end=False)
    draw_arrow(c, [(340, 82), (340, 314)], '#64748B', arrow_end=False)
    # Branches to Col A
    for ty in [122, 186, 250, 314]:
        draw_arrow(c, [(340, ty), (364, ty)], '#0F766E')
    # Top rail to Col B at x=580
    draw_arrow(c, [(340, 82), (580, 82), (580, 314)], '#64748B', dashed=True, arrow_end=False)
    draw_arrow(c, [(580, 122), (594, 122)], '#0F766E')
    draw_arrow(c, [(580, 186), (594, 186)], '#059669')
    draw_arrow(c, [(580, 250), (594, 250)], '#D97706')
    draw_arrow(c, [(580, 314), (594, 314)], '#64748B', dashed=True)

    # Bottom Role Matrix Table
    styles = getSampleStyleSheet()
    p_cell = ParagraphStyle('cell2', parent=styles['Normal'], fontName='Helvetica', fontSize=7.2, leading=9.5, textColor=colors.HexColor('#334155'))
    p_bold = ParagraphStyle('cell2b', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7.2, leading=9.5, textColor=colors.HexColor('#0F172A'))

    rows = [
        ['Role Code', 'Scope Model', 'Key Security & Workflow Isolation Rules'],
        [Paragraph('ADMIN / CD', p_bold), Paragraph('Global / Championship', p_cell),
         Paragraph('Admin sees all championships; CD is strictly scoped to assigned championship(s) and manages draws, panels, corrections, and score locking.', p_cell)],
        [Paragraph('DISTRICT_USER / VENUE_DESK', p_bold), Paragraph('District / Venue Desk', p_cell),
         Paragraph('District Secretaries view/approve only their own district entries; Venue Desk clears original docs & fee before entries become draw-eligible.', p_cell)],
        [Paragraph('STAGE_MANAGER / JUDGES', p_bold), Paragraph('Active JudgePanel Seat', p_cell),
         Paragraph('Judges access only seats assigned on active panels. In Artistic Pair, Evaluator 1 scores Player 1 only and Evaluator 2 scores Player 2 only.', p_cell)],
        [Paragraph('CHIEF_JUDGE / JURY', p_bold), Paragraph('Review & Governance', p_cell),
         Paragraph('Chief Judge audits score variance and panel trimming; Jury resolves formal appeals logged under /appeals/create/ without altering raw judge identity privacy.', p_cell)],
    ]
    draw_table(c, rows, [145, 130, 506.89], 30, 364)
    c.showPage()


def build_page_3(c):
    draw_chrome(c, 3, 3, 'FLOWCHART 3 OF 3 — LIVE MAT SCORING STATE MACHINE & COP FORMULAS')
    draw_title_block(
        c,
        'Mat Execution State Machine & Discipline Rules',
        'Performance status transitions on the competition floor, parallel judge desk controls, and official COP scoring calculations.'
    )

    c.saveState()
    c.setFillColor(colors.HexColor('#FFFFFF'))
    c.setStrokeColor(colors.HexColor('#E2E8F0'))
    c.setLineWidth(0.8)
    c.roundRect(30, y_top(360), PAGE_W - 60, 280, 8, stroke=1, fill=1)
    c.restoreState()

    # Row 1: PerformanceStatus top flow (y=96..150)
    draw_box(c, 42, 96, 116, 52, 'PENDING', 'Checked-In on Stage', 'Batch Queued', 'muted')
    draw_box(c, 186, 96, 132, 52, 'IN_PROGRESS', 'Stage Manager Pushed', 'Desks Unlocked', 'action')
    draw_box(c, 346, 96, 142, 52, 'HELD / STOPPED', 'Emergency / Music Pause', 'STOPPED_PENDING_DECISION', 'warn')
    draw_box(c, 516, 96, 132, 52, 'SUBMITTED', 'All Desks Validated', 'No Blank Scores Allowed', 'success')
    draw_box(c, 676, 96, 124, 52, 'CHIEF_REVIEWED', 'Variance Audit', 'Chief Judge OK', 'warn')

    # Row 2: Parallel Desks during IN_PROGRESS (y=186..244)
    draw_box(c, 42, 186, 178, 56, 'D Judges (D1-D5)', 'Blank Input -> 0.25 Steps Only', 'Image + Code + BV Only (No Names)', 'action')
    draw_box(c, 236, 186, 178, 56, 'Time Judges (T1-T2)', 'Trad Hold Secs (Annexure A/B)', 'Music 150-180s TW/TA & Overtime', 'action')
    draw_box(c, 430, 186, 184, 56, 'Evaluator(s)', 'Valid / Invalid & Sequence Check', 'Artistic Pair: Eval 1->P1, Eval 2->P2', 'action')
    draw_box(c, 630, 186, 170, 56, 'Artistry (A1-A2)', '5 Criteria (Max 20) Net Avg', 'Music Disciplines Only', 'action')

    # Row 3: Review, Appeals, Finalize, Publish (y=284..342)
    draw_box(c, 42, 286, 172, 54, 'PROVISIONAL_RELEASED', 'Protest Window Open', 'Awaiting Final Sign-Off', 'warn')
    draw_box(c, 244, 286, 182, 54, 'Appeals / CD Corrections', 'Jury Ruling or Authorized Edit', 'Can Transition to DISQUALIFIED', 'warn')
    draw_box(c, 456, 286, 172, 54, 'CD_FINALIZED', 'Decimal Engine + Tie-Breaks', 'Official Rank Locked', 'success')
    draw_box(c, 658, 286, 142, 54, 'Publish & Progress', 'Live Screen & Scoreboard', 'QF->SF->Final & QR Certs', 'success')

    # Arrows
    draw_arrow(c, [(158, 122), (186, 122)], '#0F766E')
    draw_arrow(c, [(318, 114), (346, 114)], '#D97706', dashed=True)
    draw_arrow(c, [(346, 132), (318, 132)], '#0F766E', dashed=True)
    # IN_PROGRESS -> Parallel Desks bus at y=168
    draw_arrow(c, [(252, 148), (252, 168)], '#0F766E', arrow_end=False)
    draw_arrow(c, [(131, 168), (715, 168)], '#0F766E', arrow_end=False)
    for px in [131, 325, 522, 715]:
        draw_arrow(c, [(px, 168), (px, 186)], '#0F766E')
    # Parallel Desks -> SUBMITTED bus at y=258, routed up through gap x=622 between Eval(614) & Art(630)
    draw_arrow(c, [(131, 242), (131, 258), (715, 258), (715, 242)], '#059669', arrow_end=False)
    draw_arrow(c, [(325, 242), (325, 258)], '#059669', arrow_end=False)
    draw_arrow(c, [(522, 242), (522, 258)], '#059669', arrow_end=False)
    draw_arrow(c, [(622, 258), (622, 148)], '#059669')
    # SUBMITTED -> CHIEF_REVIEWED
    draw_arrow(c, [(648, 122), (676, 122)], '#D97706')
    # CHIEF_REVIEWED -> PROVISIONAL (route around right margin x=806 and gap y=272)
    draw_arrow(c, [(738, 148), (738, 168), (806, 168), (806, 272), (128, 272), (128, 286)], '#D97706')
    # Row 3 horizontal
    draw_arrow(c, [(214, 313), (244, 313)], '#D97706')
    draw_arrow(c, [(426, 313), (456, 313)], '#059669')
    draw_arrow(c, [(628, 313), (658, 313)], '#059669')

    # Bottom Discipline Rules Table
    styles = getSampleStyleSheet()
    p_cell = ParagraphStyle('cell3', parent=styles['Normal'], fontName='Helvetica', fontSize=7.2, leading=9.5, textColor=colors.HexColor('#334155'))
    p_bold = ParagraphStyle('cell3b', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=7.2, leading=9.5, textColor=colors.HexColor('#0F172A'))

    rows = [
        ['Discipline', 'Asanas / Items', 'Official Scoring Formula & Key Input Controls', 'Tie-Break & Invalidity Rules'],
        [Paragraph('Traditional Yogasana', p_bold), Paragraph('7 Asanas (Compulsory BV 1.0 + Optional)', p_cell),
         Paragraph('Item = (Posture [max 6.0] + Stability [max 2.0] + Timing Hold [max 2.0]) x BV. Blank defaults; 0.25 step enforcement.', p_cell),
         Paragraph('Evaluator invalidity zeroes affected D-item. Tie-break: Compulsory score total.', p_cell)],
        [Paragraph('Artistic Single', p_bold), Paragraph('10 Declared Asanas + Artistry (150-180s)', p_cell),
         Paragraph('Total = Trimmed Mean D x BV + Artistry Net (max 20) - Evaluator/Time Penalties (-1.0 per 5s bracket).', p_cell),
         Paragraph('4/5 judge panel trimming drops highest & lowest. Tie-break: Artistry score.', p_cell)],
        [Paragraph('Artistic Pair', p_bold), Paragraph('10 Items (Eval 1 -> P1, Eval 2 -> P2)', p_cell),
         Paragraph('Item = (((P1 Exec x BV + P2 Exec x BV) / 2) + Formation Exec) / 2, averaged across panel + Artistry - Deductions.', p_cell),
         Paragraph('Separate P1/P2 evaluators prevent cross-player overwrite; pair counts once in trophies.', p_cell)],
        [Paragraph('Rhythmic Pair', p_bold), Paragraph('10 Synchronized Asanas (No Contact)', p_cell),
         Paragraph('Item = ((P1 Exec + P2 Exec) / 2) x Shared BV, plus Artistry Net minus Time/Evaluator penalties.', p_cell),
         Paragraph('Large posture image + Code + Shared BV only on judge screens; blank inputs required before submit.', p_cell)],
    ]
    draw_table(c, rows, [105, 145, 305, 226.89], 30, 370)
    c.showPage()


def main():
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    c = canvas.Canvas(OUTPUT_PATH, pagesize=landscape(A4))
    c.setTitle('TYSA Score — Official Software Workflow Flowchart')
    c.setAuthor('Telangana Yogasana Sports Association (TYSA)')
    build_page_1(c)
    build_page_2(c)
    build_page_3(c)
    c.save()
    print(f'Successfully generated {OUTPUT_PATH}')


if __name__ == '__main__':
    main()
