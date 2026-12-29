import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flash_profile as FP
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION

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
        tb(s, 0.6, 7.05, 9, 0.25, f"{FP.site} warehouse (EWM {FP.warehouse})  |  {FP.customer}", 9, color=GREY)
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
