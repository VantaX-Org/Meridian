import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from content import *
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION

OUT = os.path.expanduser("~/Downloads/EWM_PDC_Diagnosis_2026-11-25.pptx")
NAVY, SLATE, AMBER, RED, GREEN = "1B2A41", "324A5F", "E8A33D", "C8553D", "3E8E63"
GREY, LIGHT, WHITE, INK, PALE = "6B7280", "F4F5F7", "FFFFFF", "1F2933", "DDE3EA"
HEAD, BODY = "Cambria", "Calibri"
rgb = RGBColor.from_string

prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
BLANK = prs.slide_layouts[6]
N = [0]


def tb(s, x, y, w, h, text, size=14, bold=False, color=INK, font=BODY, align=PP_ALIGN.LEFT,
       anchor=MSO_ANCHOR.TOP, italic=False, space=0):
    box = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    for m in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(tf, m, 0)
    paras = text if isinstance(text, list) else [text]
    for i, p in enumerate(paras):
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        para.alignment = align
        para.space_after = Pt(space)
        runs = p if isinstance(p, list) else [(p, {})]
        for t, o in runs:
            r = para.add_run()
            r.text = t
            f = r.font
            f.size = Pt(o.get("size", size)); f.bold = o.get("bold", bold); f.italic = italic
            f.name = o.get("font", font); f.color.rgb = rgb(o.get("color", color))
    return box


def rect(s, x, y, w, h, fill, shape=MSO_SHAPE.RECTANGLE, line=None):
    sh = s.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    sh.fill.solid(); sh.fill.fore_color.rgb = rgb(fill)
    if line:
        sh.line.color.rgb = rgb(line); sh.line.width = Pt(1)
    else:
        sh.line.fill.background()
    sh.shadow.inherit = False
    return sh


def slide(title, kicker=None, dark=False, notes=""):
    s = prs.slides.add_slide(BLANK)
    N[0] += 1
    bg = s.background.fill; bg.solid(); bg.fore_color.rgb = rgb(NAVY if dark else WHITE)
    if kicker:
        tb(s, 0.6, 0.35, 12, 0.3, kicker.upper(), 11, True, AMBER)
    if title:
        tb(s, 0.6, 0.62, 12.1, 0.9, title, 26, True, WHITE if dark else NAVY, HEAD)
    if not dark:
        tb(s, 0.6, 7.05, 9, 0.25, "PDC warehouse (EWM 4000) diagnosis  |  25 November 2026", 9, color=GREY)
        tb(s, 12.2, 7.05, 0.5, 0.25, str(N[0]), 9, color=GREY, align=PP_ALIGN.RIGHT)
    if notes:
        s.notes_slide.notes_text_frame.text = notes
    return s


def style_chart(ch, legend=True, size=11):
    ch.font.size = Pt(size); ch.font.name = BODY; ch.font.color.rgb = rgb(INK)
    ch.has_legend = legend
    if legend:
        ch.legend.position = XL_LEGEND_POSITION.TOP; ch.legend.include_in_layout = False
        ch.legend.font.size = Pt(size)
    try:
        va = ch.value_axis
        va.major_gridlines.format.line.color.rgb = rgb(PALE)
        va.format.line.fill.background()
        va.tick_labels.font.color.rgb = rgb(GREY)
        ch.category_axis.tick_labels.font.color.rgb = rgb(GREY)
        ch.category_axis.format.line.color.rgb = rgb(PALE)
    except Exception:
        pass


def chart(s, kind, x, y, w, h, cats, series, colors, legend=True, labels=False, fmt='#,##0', title=None, size=11):
    cd = CategoryChartData(); cd.categories = cats
    for name, vals in series:
        cd.add_series(name, vals)
    ch = s.shapes.add_chart(kind, Inches(x), Inches(y), Inches(w), Inches(h), cd).chart
    style_chart(ch, legend, size)
    if title:
        ch.has_title = True; ch.chart_title.text_frame.text = title
        p = ch.chart_title.text_frame.paragraphs[0]; p.runs[0].font.size = Pt(13); p.runs[0].font.bold = True
        p.runs[0].font.color.rgb = rgb(NAVY)
    else:
        ch.has_title = False
    line_kind = kind in (XL_CHART_TYPE.LINE_MARKERS, XL_CHART_TYPE.LINE)
    for ser, c in zip(ch.plots[0].series, colors):
        if line_kind:
            ser.format.line.color.rgb = rgb(c); ser.format.line.width = Pt(2.5); ser.smooth = False
            ser.marker.format.fill.solid(); ser.marker.format.fill.fore_color.rgb = rgb(c)
            ser.marker.format.line.color.rgb = rgb(c)
        else:
            ser.format.fill.solid(); ser.format.fill.fore_color.rgb = rgb(c)
    if labels:
        pl = ch.plots[0]; pl.has_data_labels = True
        dl = pl.data_labels; dl.number_format = fmt; dl.number_format_is_linked = False
        dl.font.size = Pt(size - 1); dl.font.color.rgb = rgb(INK)
    if not line_kind:
        try:
            ch.plots[0].gap_width = 60
        except Exception:
            pass
    return ch


def table(s, x, y, w, cols, rows, widths, size=10, head_fill=NAVY, row_h=0.4, fills=None):
    shp = s.shapes.add_table(len(rows) + 1, len(cols), Inches(x), Inches(y), Inches(w), Inches(row_h * (len(rows) + 1)))
    t = shp.table
    for i, wd in enumerate(widths):
        t.columns[i].width = Inches(wd)
    for r in range(len(rows) + 1):
        t.rows[r].height = Inches(0.32 if r == 0 else row_h)
    for r, row in enumerate([cols] + rows):
        for c, val in enumerate(row):
            cell = t.cell(r, c)
            cell.margin_left = cell.margin_right = Inches(0.06)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE if r == 0 else MSO_ANCHOR.TOP
            cell.fill.solid()
            if r == 0:
                cell.fill.fore_color.rgb = rgb(head_fill)
            elif fills and fills(r - 1, c):
                cell.fill.fore_color.rgb = rgb(fills(r - 1, c))
            else:
                cell.fill.fore_color.rgb = rgb(LIGHT if r % 2 == 0 else WHITE)
            tf = cell.text_frame; tf.word_wrap = True
            tf.text = ""
            p = tf.paragraphs[0]
            run = p.add_run(); run.text = str(val)
            run.font.size = Pt(size); run.font.name = BODY
            run.font.bold = r == 0 or c == 0
            run.font.color.rgb = rgb(WHITE if r == 0 else INK)
    return t


def stat(s, x, y, w, num, label, color=NAVY, numsize=40, dark=False):
    tb(s, x, y, w, 0.75, num, numsize, True, AMBER if dark else color, HEAD)
    tb(s, x, y + 0.8, w, 0.7, label, 12, color=PALE if dark else GREY)


PRIO_FILL = {"Critical": "F6D5CE", "High": "FBE9CC", "Medium": "E3EAF2", "Low": LIGHT}

# 1 Title -----------------------------------------------------------------
s = slide(None, dark=True, notes=(
    "Purpose: explain what is going wrong at the Parts Distribution Centre since EWM went live on 13 September 2026, "
    "why it is happening, what has been changed since go-live and what each change did to operations, and the "
    "list of open problems with fixes. Sources: the PEW system extract of 25 November 2026, the 15 PDC emails "
    "of 17-25 November and the six walkthrough transcripts. The companion workbook holds the full detail."))
tb(s, 0.8, 0.9, 11, 0.35, "PARTS DISTRIBUTION CENTRE  |  EWM WAREHOUSE 4000", 13, True, AMBER)
tb(s, 0.8, 1.45, 11.5, 1.9, "Eleven weeks after go-live: what is going wrong at PDC, why, and how to fix it", 38, True, WHITE, HEAD)
tb(s, 0.8, 3.45, 11, 0.5, "System diagnosis, review of fixes since go-live, and a 12-week recovery plan", 17, color=PALE)
for i, (n, l) in enumerate([("2,817", "lines picked and packed\nbut never goods-issued"),
                            ("11,269", "picks confirmed with zero\nquantity since go-live"),
                            ("79%", "of goods issues later\nthan planned"),
                            ("28", "open problems, 3 critical\nand 11 high")]):
    rect(s, 0.8 + i * 3.0, 4.55, 2.75, 1.75, SLATE, MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.08
    tb(s, 1.0 + i * 3.0, 4.7, 2.4, 0.7, n, 34, True, AMBER, HEAD)
    tb(s, 1.0 + i * 3.0, 5.45, 2.4, 0.8, l, 12, color=WHITE)
tb(s, 0.8, 6.75, 11, 0.3, "Prepared 25 November 2026  |  Read-only analysis of PEW client 100, PDC emails and walkthroughs", 11, color=PALE)

# 2 Executive summary -----------------------------------------------------
s = slide("The system releases work for stock that is not there, and nothing stops bad work flowing through",
          "Executive summary", notes=(
    "The four headline messages. Each is backed by system figures on the following slides. The single most "
    "important point: most of the trouble is not the software failing, it is settings that let wrong data through, "
    "master data that was never completed, and process steps nobody owns since the go-live consultant left."))
msgs = [
    ("1", "Stock in the system does not match the shelf",
     "11,269 zero-quantity picks and 5,100 short-pick flags. 31,261 of 37,799 units requested were not found. Counting stopped on 8 November."),
    ("2", "Outbound is jammed at the last step",
     "2,817 lines are picked but not issued. The five-minute automatic goods issue now pushes out deliveries without checks, so branches such as Brits cannot receive them."),
    ("3", "Product data is too poor for EWM to work",
     "6,922 products have no volume and 6,517 no weight. 195 show impossible sizes. The weight check was switched off rather than fixing the data."),
    ("4", "Fixes since go-live treated symptoms",
     "Of 13 changes, most cleared a backlog or silenced an error. Several created new work: 12,123 cancelled picks in one week, 5,761 picks in one day, wrong goods issues."),
]
for i, (n, h, b) in enumerate(msgs):
    y = 1.75 + i * 1.28
    c = rect(s, 0.6, y, 0.62, 0.62, AMBER, MSO_SHAPE.OVAL)
    tb(s, 0.6, y + 0.08, 0.62, 0.45, n, 20, True, NAVY, HEAD, PP_ALIGN.CENTER)
    tb(s, 1.45, y - 0.02, 6.4, 0.4, h, 16, True, NAVY)
    tb(s, 1.45, y + 0.38, 6.4, 0.85, b, 12, color=INK)
rect(s, 8.3, 1.75, 4.45, 4.95, LIGHT, MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.04
tb(s, 8.6, 1.95, 3.9, 0.35, "What to do first (week 1)", 15, True, NAVY)
tb(s, 8.6, 2.45, 3.9, 4.2, [
    [("Put controls on the automatic goods issue ", {"bold": True}), ("so only complete, packed deliveries post.", {})],
    [("Clear the 2,817 picked-not-issued lines ", {"bold": True}), ("and the error-code-3 receipts at branches.", {})],
    [("Correct the 339 impossible product sizes ", {"bold": True}), ("that send parts to the wrong bins.", {})],
    [("Check the ECC-EWM interface queue daily ", {"bold": True}), ("so orders stop disappearing.", {})],
    [("Then: ", {"bold": True, "color": RED}), ("switch on the stock availability check and recount fast-moving zones.", {})],
], 12.5, space=10)

# 3 Picks vs cancellations -------------------------------------------------
s = slide("Pick work has been unstable since go-live, with cancellations spiking when stock moved location",
          "What is going wrong: picking", notes=(
    "Weekly picks confirmed versus picks cancelled from the warehouse task table. The week of 21 September had "
    "12,123 cancelled picks (58.7% of all pick tasks closed that week), 7,012 on 21 September alone. That lines up "
    "with the storage location change from 4000 to 2000. The week of 26 October shows the second spike when the "
    "machine-down number range was extended and about 4,000 lines released at once. 23 November is a part week."))
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 0.5, 1.55, 8.4, 5.3, WEEKS,
      [("Picks confirmed", [w[0] for w in WEEKLY]), ("Picks cancelled", [w[1] for w in WEEKLY])], [SLATE, RED])
tb(s, 9.2, 1.7, 3.6, 0.4, "What the chart shows", 15, True, NAVY)
tb(s, 9.2, 2.2, 3.6, 4.6, [
    [("12,123 picks cancelled ", {"bold": True, "color": RED}), ("in the week of 21 September, more than were confirmed. Stock moved from storage location 4000 to 2000 and EWM lost sight of it.", {})],
    [("1,980 cancelled ", {"bold": True, "color": RED}), ("in the week of 26 October, when the machine-down number range was extended and about 4,000 lines arrived at once.", {})],
    [("Confirmed picks ", {"bold": True}), ("swing between 4,100 and 9,300 a week. Capacity is not the limit; stock accuracy and released work are.", {})],
    [("* 23 Nov is a part week (to 25 Nov).", {"color": GREY, "size": 10})],
], 12, space=10)

# 4 Outbound backlog ---------------------------------------------------------
s = slide("Picked goods are not being issued, and deliveries leave about a week late",
          "What is going wrong: outbound", notes=(
    "Left: lines released for picking and not issued, and lines with a confirmed pick and not issued, measured at "
    "each week end. Right: median days that goods issue posted after the planned date, by week. 3,686 of 5,020 open "
    "lines have no planned goods issue date at all, so the warehouse cannot sequence by due date."))
chart(s, XL_CHART_TYPE.LINE_MARKERS, 0.5, 1.55, 6.3, 4.6, [b[0] for b in BACKLOG],
      [("Released, not issued", [b[1] for b in BACKLOG]), ("Picked, not issued", [b[2] for b in BACKLOG])],
      [SLATE, RED], title="Open outbound lines at week end")
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 7.0, 1.55, 5.8, 4.6, WEEKS,
      [("Median days late", [w[5] for w in WEEKLY])], [AMBER], legend=False, labels=True, fmt='0.0',
      title="Median days goods issue was late")
tb(s, 0.6, 6.3, 12.2, 0.7, [[("Picked-not-issued lines rose to 3,126 by 25 November, the highest since go-live week. ", {"bold": True}),
    ("79% of goods issues post later than planned. Lateness peaked at 11.7 days in the week the automatic goods issue job started clearing old deliveries.", {})]], 12.5)

# 5 Inbound ----------------------------------------------------------------
s = slide("Receiving and putaway cannot keep up, so stock sits in the building but cannot be sold",
          "What is going wrong: inbound", notes=(
    "Left: confirmed putaway tasks per week. Throughput has grown with the second shift, peaking at 18,039 in the "
    "week of 16 November. Right: open tasks by age. 766 putaway tasks are older than 30 days. 1,038 inbound lines "
    "sit on staging bay PARKBAY-01. About 50 containers are paying demurrage."))
chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, 0.5, 1.55, 6.0, 4.6, WEEKS,
      [("Putaways confirmed", [w[2] for w in WEEKLY])], [SLATE], legend=False, title="Putaways confirmed per week")
ch = chart(s, XL_CHART_TYPE.BAR_STACKED, 6.7, 1.55, 6.1, 4.6, [a[0] for a in AGEING],
           [("Under 7 days", [a[1] for a in AGEING]), ("7-14 days", [a[2] for a in AGEING]),
            ("15-30 days", [a[3] for a in AGEING]), ("Over 30 days", [a[4] for a in AGEING])],
           ["A9B8C9", "7F93AA", AMBER, RED], title="Open warehouse tasks by age", size=10)
ch.plots[0].overlap = 100
tb(s, 0.6, 6.3, 12.2, 0.7, [[("2,794 received lines are not put away; 766 putaway tasks are over 30 days old. ", {"bold": True}),
    ("Receiving fell from about 2,000 to about 300 lines a day after go-live, and goods are parked when the system cannot find a bin that fits.", {})]], 12.5)

# 6 Master data ------------------------------------------------------------
s = slide("Product sizes and weights are missing or impossible, so EWM cannot choose the right bin",
          "What is going wrong: master data", notes=(
    "Counts from the warehouse task and product extracts. Dimensions were loaded in metres instead of centimetres for "
    "some products, giving 157,236.66 cubic metres per piece. About 200,000 of 300,000 products were loaded with "
    "incomplete data. The weight check was removed in October because these values kept triggering errors."))
ch = chart(s, XL_CHART_TYPE.BAR_CLUSTERED, 0.5, 1.55, 7.6, 5.3, [m[0] for m in MASTER][::-1],
           [("Count", [m[1] for m in MASTER][::-1])], [SLATE], legend=False, labels=True)
ch.plots[0].series[0].points[5].format.fill.solid(); ch.plots[0].series[0].points[5].format.fill.fore_color.rgb = rgb(RED)
ch.plots[0].series[0].points[4].format.fill.solid(); ch.plots[0].series[0].points[4].format.fill.fore_color.rgb = rgb(RED)
tb(s, 8.5, 1.7, 4.3, 0.4, "How it plays out on the floor", 15, True, NAVY)
tb(s, 8.5, 2.2, 4.3, 4.6, [
    [("Wrong bins. ", {"bold": True}), ("A pump is sent to the mezzanine; putaway fails and the part is parked.", {})],
    [("Holding area fills. ", {"bold": True}), ("7,107 tasks went to holding; median stay 3.1 days, one in ten more than 12.8 days.", {})],
    [("Safety risk. ", {"bold": True, "color": RED}), ("With the weight check off, heavy items can go to shelves that cannot carry them.", {})],
    [("No planning. ", {"bold": True}), ("Bin space and truck loads cannot be planned without volume and weight.", {})],
], 12.5, space=10)

# 7 Priority ---------------------------------------------------------------
s = slide("Four in five picks are marked high priority, so real machine-down orders wait in the queue",
          "What is going wrong: order priority", notes=(
    "Share of pick tasks by priority per week. Emergency is about 2%, high about 81%, normal about 17%. Normal orders "
    "wait a median 8.5 days past their planned date. Branches raise everything as high to get it picked at all."))
chart(s, XL_CHART_TYPE.COLUMN_STACKED_100, 0.5, 1.55, 8.4, 5.3, WEEKS,
      [("Emergency", [p[0] for p in PRIO]), ("High", [p[1] for p in PRIO]), ("Normal", [p[2] for p in PRIO])],
      [RED, AMBER, "A9B8C9"])
stat(s, 9.3, 1.8, 3.4, "81%", "of picks are high priority, so the label no longer separates urgent from routine work", AMBER)
stat(s, 9.3, 3.6, 3.4, "8.5 days", "median wait past plan for normal-priority orders", SLATE)
stat(s, 9.3, 5.25, 3.4, "2%", "are true emergencies (machine down), competing with everything else", RED)

# 8 Root causes ------------------------------------------------------------
cats = {"Configuration": 0, "Process": 0, "Data (master or migration)": 0, "People": 0, "Scope or monitoring": 0}
for p in PROBLEMS:
    t = p[5].lower()
    cats["Configuration"] += "configuration" in t
    cats["Process"] += "process" in t
    cats["Data (master or migration)"] += "data" in t
    cats["People"] += "people" in t
    cats["Scope or monitoring"] += ("scope" in t or "monitoring" in t)
s = slide("Four root causes sit behind the 28 problems", "Root causes", notes=(
    "Count of open problems that each root cause type contributes to (a problem can have more than one). "
    "The customer counter wait (P28) is the combined outcome and is not counted. " +
    "; ".join(f"{k}: {v}" for k, v in cats.items())))
chart(s, XL_CHART_TYPE.BAR_CLUSTERED, 0.5, 1.55, 5.4, 5.2, list(cats)[::-1], [("Problems", list(cats.values())[::-1])],
      [SLATE], legend=False, labels=True, title="Problems each cause contributes to")
rc = [
    ("Settings let wrong work through", "Orders release against stock that is not on the shelf (P01). Goods issue posts without checking quantity or packing (P03). The weight check is off (P08). Planned dates are blank (P11).", RED),
    ("Data was never completed", "Product sizes and weights missing or in the wrong unit (P07). Pre-go-live orders not converted (P12). Stock location changed from 4000 to 2000 after go-live.", AMBER),
    ("Process steps have no owner", "No outbound coordinator, no holding-area owner, no daily count quota, no daily interface check, no priority rules for branches (P02, P05, P09, P10, P16).", SLATE),
    ("Too few people know EWM", "The go-live consultant left after six weeks; one consultant remains (P21). Nobody took over measuring parts. Receiving fell from 2,000 to 300 lines a day (P25).", GREEN),
]
for i, (h, b, c) in enumerate(rc):
    y = 1.6 + i * 1.33
    rect(s, 6.3, y, 0.12, 1.15, c)
    tb(s, 6.6, y, 6.2, 0.35, h, 15, True, NAVY)
    tb(s, 6.6, y + 0.38, 6.2, 0.85, b, 11.5)

# 9 Order traces -----------------------------------------------------------
s = slide("Real orders show how these causes turn into weeks of waiting for customers",
          "How it plays out in the business", notes=(
    "Traced from the warehouse task and delivery history for documents named in the PDC emails. "
    "The oil sample kit case is the clearest: short-picked from bin L66-07C01 on 16 October, then picked from the "
    "same bin in four minutes on 16 November. Documents not found in EWM point to pre-go-live orders or the interface."))
rows = [(t[0], t[1], t[2], t[3], t[4]) for t in TRACES[:8]]
table(s, 0.6, 1.55, 12.13, ["Document", "What", "What happened in the system", "Effect on the customer", "Problems"],
      rows, [1.75, 1.75, 4.6, 3.1, 0.93], size=10, row_h=0.6)

# 10 Fix timeline ------------------------------------------------------------
s = slide("Thirteen changes since go-live: most cleared a symptom, and several created new work",
          "Fixes since go-live", notes=(
    "Timeline of changes found in the system data, emails and walkthroughs. Dates marked approximate come from the "
    "emails and walkthroughs; two dates (21 September, 29 October) are inferred from spikes in the system data. "
    "The next three slides give each change, why it was made and what it caused in operations."))
tl = [("13 Sep", "EWM go-live", GREEN), ("Sep", "Bin sizes corrected", GREEN), ("~21 Sep", "Storage location\n4000 to 2000", RED),
      ("Sep-Oct", "6,000 SKUs captured\nby one person", AMBER), ("Oct", "Weight check\nswitched off", RED),
      ("Oct", "Cancel missing-stock\norders (workaround)", AMBER), ("End Oct", "Go-live consultant\nleaves", RED),
      ("~29 Oct", "Number range extended,\n555 bins added", AMBER), ("Oct-Nov", "Scale bought", AMBER),
      ("Oct-Dec", "Second shift\nand 2 contractors", AMBER), ("~17 Nov", "5-minute automatic\ngoods issue", RED),
      ("Nov", "Coordinator check\nfor some branches", GREEN), ("Ongoing", "Manual 4000/2000\nstock moves", AMBER)]
x0, x1, ly = 0.9, 12.45, 3.9
ln = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x0), Inches(ly), Inches(x1), Inches(ly))
ln.line.color.rgb = rgb(SLATE); ln.line.width = Pt(2.5)
step = (x1 - x0) / (len(tl) - 1)
for i, (d, l, c) in enumerate(tl):
    x = x0 + i * step
    rect(s, x - 0.13, ly - 0.13, 0.26, 0.26, c, MSO_SHAPE.OVAL)
    up = i % 2 == 0
    tb(s, x - 0.85, ly - 1.55 if up else ly + 0.35, 1.7, 0.3, d, 12, True, NAVY, align=PP_ALIGN.CENTER)
    tb(s, x - 0.85, ly - 1.2 if up else ly + 0.68, 1.7, 0.8, l, 10.5, align=PP_ALIGN.CENTER)
for i, (l, c) in enumerate([("Helped operations", GREEN), ("Helped partly, side effects", AMBER), ("Created new problems or risk", RED)]):
    rect(s, 0.9 + i * 3.4, 6.2, 0.22, 0.22, c, MSO_SHAPE.OVAL)
    tb(s, 1.22 + i * 3.4, 6.18, 3.0, 0.3, l, 12)

# 11-13 Fix detail tables ----------------------------------------------------
chunks = [FIXES[0:5], FIXES[5:9], FIXES[9:13]]
for k, ch_ in enumerate(chunks):
    s = slide(f"What each change did to operations ({k + 1} of 3)", "Fixes since go-live", notes=(
        "For each change: when, what, why it was made, what it caused in day-to-day operations, and current status. "
        "Evidence and date confidence for each row are in the Fixes since go-live sheet of the workbook."))
    rows = [(f[0], f[1], f[2], f[3], f[4]) for f in ch_]
    table(s, 0.6, 1.55, 12.13, ["When", "Change", "Why it was made", "What it caused in operations", "Status"],
          rows, [1.35, 2.6, 2.6, 4.13, 1.45], size=10.5, row_h=1.0)

# 14-16 Critical and high problems -------------------------------------------
ch_list = [p for p in PROBLEMS if p[8] in ("Critical", "High")]
ch_list.sort(key=lambda p: (p[8] != "Critical", p[0]))
parts = [ch_list[0:5], ch_list[5:10], ch_list[10:]]
for k, part in enumerate(parts):
    s = slide(f"Critical and high problems, and how to fix them ({k + 1} of 3)", "Existing problems", notes=(
        "Each row: the problem in business terms, how it plays out, the fix, and the suggested owner and effort. "
        "The workbook Problems sheet adds what the system shows, root cause and root cause type for every row."))
    rows = [(f"{p[0]}\n{p[8]}", p[2], p[6], p[7], f"{p[9]}\n{p[10]}") for p in part]
    table(s, 0.6, 1.5, 12.13, ["ID", "Problem", "How it plays out in the business", "Fix", "Owner and effort"],
          rows, [0.8, 2.3, 3.2, 4.33, 1.5], size=10, row_h=1.02,
          fills=lambda r, c, part=part: PRIO_FILL[part[r][8]] if c == 0 else None)

# 17 Medium and low --------------------------------------------------------
ml = [p for p in PROBLEMS if p[8] in ("Medium", "Low")]
s = slide("Medium and low problems to fix once the flow is stable", "Existing problems", notes=(
    "Fourteen medium and low problems. Full root cause and fix steps for each are in the workbook Problems sheet."))
rows = [(p[0], p[8], p[2], p[7].split(" 2)")[0].replace("1) ", ""), p[9], p[10]) for p in ml]
table(s, 0.6, 1.45, 12.13, ["ID", "Priority", "Problem", "First fix step", "Owner", "Effort"], rows,
      [0.55, 0.8, 3.6, 4.6, 1.75, 0.83], size=9, row_h=0.36,
      fills=lambda r, c: PRIO_FILL[ml[r][8]] if c == 1 else None)

# 18 Roadmap ---------------------------------------------------------------
s = slide("A 12-week plan: stop the damage, make the stock true, restore flow, then run it properly",
          "Recovery roadmap", notes=(
    "Four waves. Week 1 stops new damage. Weeks 2-4 make system stock match the shelf, which removes the biggest "
    "source of cancelled and short picks. Weeks 4-8 clear the inbound and holding backlog and fix master data. "
    "Weeks 8-12 put in the controls and reporting that let PDC run without one consultant."))
wc = [RED, AMBER, SLATE, GREEN]
for i, (when, goal, acts) in enumerate(ROADMAP):
    x = 0.6 + i * 3.08
    hd = rect(s, x, 1.6, 2.95, 1.0, wc[i], MSO_SHAPE.CHEVRON if i else MSO_SHAPE.PENTAGON)
    tb(s, x + 0.35, 1.68, 2.3, 0.35, when, 13, True, WHITE)
    tb(s, x + 0.35, 2.03, 2.3, 0.45, goal, 15, True, WHITE, HEAD)
    rect(s, x, 2.85, 2.85, 3.95, LIGHT, MSO_SHAPE.ROUNDED_RECTANGLE).adjustments[0] = 0.05
    tb(s, x + 0.2, 3.05, 2.45, 3.7, [[("•  ", {"bold": True, "color": wc[i]}), (a, {})] for a in acts], 12, space=10)

# 19 Next steps ------------------------------------------------------------
s = slide("Decisions needed this week", "Next steps", dark=True, notes=(
    "Five decisions for PDC and parts management. Without named owners, the pattern since go-live repeats: "
    "a symptom is cleared, the cause stays, and new work appears elsewhere."))
steps = [("Approve controls on the automatic goods issue", "EWM consultant, this week (P03)"),
         ("Name an outbound coordinator per shift and a holding-area owner", "PDC Manager (P02, P09)"),
         ("Approve a wall-to-wall count of zones 0010, 0020 and 0120", "Inventory Controller, weeks 2-4 (P01, P05)"),
         ("Stand up a measuring team with the new scale", "Master Data Lead, top 10,000 parts (P07, P08)"),
         ("Name two internal EWM key users", "PDC Manager, handover from the remaining consultant (P21)")]
for i, (h, o) in enumerate(steps):
    y = 1.75 + i * 1.0
    rect(s, 0.8, y, 0.62, 0.62, AMBER, MSO_SHAPE.OVAL)
    tb(s, 0.8, y + 0.08, 0.62, 0.45, str(i + 1), 20, True, NAVY, HEAD, PP_ALIGN.CENTER)
    tb(s, 1.7, y - 0.02, 10.5, 0.4, h, 18, True, WHITE)
    tb(s, 1.7, y + 0.4, 10.5, 0.35, o, 13, color=PALE)
tb(s, 0.8, 6.85, 11.5, 0.3, "Full detail: EWM_PDC_Diagnosis_2026-11-25.xlsx (problems, fixes, weekly figures, order traces, evidence)", 11, color=PALE)

prs.save(OUT)
print("saved", OUT, N[0], "slides", cats)
