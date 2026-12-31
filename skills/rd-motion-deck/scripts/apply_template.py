"""Put a PptxGenJS deck (written in template mode) onto the real slide masters of any PowerPoint template.

  python apply_template.py inspect company.pptx --map template_map.json
  python apply_template.py apply content.pptx --template company.pptx --map template_map.json --out deck.pptx

inspect  lists every layout and placeholder, the theme fonts and the colors, and writes a suggested map
         (which layout is the cover / content / section / closing page, which placeholder holds the title).
         The map is a guess: check it against the template and edit the JSON when it is wrong.
apply    drops the template's sample slides, creates new slides from its own layouts, fills the title
         placeholders, and moves everything else (text, pictures, videos, tables, charts, web links,
         speaker notes) into the content area, scaled to the template's slide size.

The template is only read, never changed. .pptx and .potx work; .pptm / .potm / .ppt do not.
Content is written with deck_helpers.js: makeDeck(pptx, { template: true, ... }). See SKILL.md section 5.
Needs python-pptx 1.x.
"""
import argparse
import copy
import io
import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path

try:
    from pptx import Presentation
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.opc.package import Part, _Relationship
    from pptx.opc.packuri import PackURI
    from pptx.oxml.ns import qn
except ImportError:
    sys.exit("python-pptx is missing. Install it with: python -m pip install python-pptx")

sys.stdout.reconfigure(errors="replace")
EMU = 914400
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
SRC_W, SRC_H = 13.333, 7.5                 # deck_helpers.js coordinates (LAYOUT_WIDE)
SRC_AREA = (0.6, 2.0, 12.1, 4.95)          # x, y, w, h below the title in deck_helpers.js
KINDS = ("cover", "content", "section", "closing")
FIELDS = ("title", "subtitle", "presenter")
CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")


def open_template(path):
    p = Path(path)
    if p.suffix.lower() not in (".pptx", ".potx"):
        sys.exit(f"{p.name}: only .pptx and .potx are supported. Save the template as .pptx in PowerPoint first.")
    data = p.read_bytes()
    if not zipfile.is_zipfile(io.BytesIO(data)):
        sys.exit(f"{p.name}: not a readable .pptx (password-protected or label-encrypted?). Save an unprotected copy first.")
    if p.suffix.lower() == ".potx":        # python-pptx only opens presentations: relabel an in-memory copy
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as zi, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zo:
            for n in zi.namelist():
                b = zi.read(n)
                if n == "[Content_Types].xml":
                    b = b.replace(b"presentationml.template.main+xml", b"presentationml.presentation.main+xml")
                zo.writestr(n, b)
        data = buf.getvalue()
    return Presentation(io.BytesIO(data))


# ---------- reading a template ----------
def layouts(prs):
    """[(key, layout)]; key = '<master number>:<layout name>', made unique with #2, #3 when names repeat."""
    out, seen = [], Counter()
    for mi, m in enumerate(prs.slide_masters, 1):
        for l in m.slide_layouts:
            k = f"{mi}:{l.name}"
            seen[k] += 1
            out.append((k if seen[k] == 1 else f"{k}#{seen[k]}", l))
    return out


def ptype(ph):
    return str(ph.placeholder_format.type).split(" ")[0].split(".")[-1]


def box(sh):
    v = (sh.left, sh.top, sh.width, sh.height)
    return None if None in v else [round(x / EMU, 3) for x in v]


def font_size(ph):
    e = ph._element.find(".//" + qn("a:lvl1pPr") + "/" + qn("a:defRPr"))
    if e is not None and e.get("sz"):
        return int(e.get("sz")) / 100
    return 0


def text_phs(l):
    return [p for p in l.placeholders if ptype(p) in ("TITLE", "CENTER_TITLE", "SUBTITLE", "BODY", "OBJECT") and box(p)]


def guess_fields(l, kind, W, H):
    phs = text_phs(l)
    titles = [p for p in phs if ptype(p) in ("TITLE", "CENTER_TITLE")]
    small = [p for p in phs if box(p)[3] < 0.3 * H]
    if titles:
        title = titles[0]
    else:                                  # templates that use plain text placeholders as titles: biggest type wins
        cand = [p for p in (small if kind == "content" else phs) if ptype(p) != "OBJECT"]
        title = max(cand, key=lambda p: (font_size(p), -box(p)[1]), default=None)
    out = {f: None for f in FIELDS}
    if title is None:
        return out
    out["title"] = title.placeholder_format.idx
    rest = [p for p in phs if p is not title]
    if kind == "content":
        rest = [p for p in rest if box(p)[3] < 0.12 * H and box(p)[1] < 0.35 * H and ptype(p) != "OBJECT"]
        if rest:
            out["subtitle"] = rest[0].placeholder_format.idx
    elif kind == "cover":
        named = [p for p in rest if re.search(r"presenter|speaker|author|name|講者|姓名|報告人", p.text_frame.text, re.I)]
        if named:
            out["presenter"] = named[0].placeholder_format.idx
            rest = [p for p in rest if p is not named[0]]
        subs = [p for p in rest if ptype(p) == "SUBTITLE"]
        if subs:
            out["subtitle"] = subs[0].placeholder_format.idx
    return out


def guess_area(l, fields, W, H):
    """Content area: the biggest text/object placeholder, else what is left under the title."""
    big = [p for p in l.placeholders if ptype(p) in ("BODY", "OBJECT") and box(p)
           and p.placeholder_format.idx not in fields.values() and box(p)[3] > 0.35 * H]
    if big:
        xs = [box(p) for p in big]          # two-column layouts: use the union
        x, y = min(b[0] for b in xs), min(b[1] for b in xs)
        return [x, y, round(max(b[0] + b[2] for b in xs) - x, 3), round(max(b[1] + b[3] for b in xs) - y, 3)]
    x, y, w = 0.05 * W, 0.2 * H, 0.9 * W
    for p in l.placeholders:
        if p.placeholder_format.idx in (fields["title"], fields["subtitle"]) and box(p):
            b = box(p)
            y = max(y, b[1] + b[3] + 0.02 * H)
            if p.placeholder_format.idx == fields["title"]:
                x, w = b[0], min(b[2], W - b[0] - 0.03 * W)
    return [round(v, 3) for v in (x, y, w, 0.9 * H - y)]


NAME = {
    "cover": r"cover|title slide|封面|標題投影片|标题幻灯片",
    "section": r"section|chapter|章節|區段|节标题",
    "closing": r"clos|end ?page|ending|thank|back cover|封底|結尾|結束|謝謝",
    "content": r"content|inner|title only|只有標題|標題及(內容|物件)|內頁|内容",
}
XML_TYPE = {"cover": ("title", "ctrTitle"), "section": ("secHead",), "closing": (), "content": ("titleOnly", "obj", "tx")}


def suggest(prs, prefer=""):
    W, H = prs.slide_width / EMU, prs.slide_height / EMU
    ls = layouts(prs)
    used = Counter(id(s.slide_layout._element) for s in prs.slides)
    result = {}
    for kind in KINDS:
        best = None
        for n, (k, l) in enumerate(ls):
            f = guess_fields(l, kind, W, H)
            t = l._element.get("type", "")
            hit = bool(re.search(NAME[kind], l.name, re.I)) * 4 + (t in XML_TYPE[kind]) * 3
            if kind != "closing" and f["title"] is None:
                continue
            if not hit:
                continue
            other = any(re.search(NAME[o], l.name, re.I) for o in KINDS if o != kind and o != "content")
            score = hit - 5 * other + (id(l._element) in used) * 1 - n * 0.01
            if kind == "content":           # a full-width single content area is what the helpers draw on
                a = guess_area(l, f, W, H)
                score += 2 * (a[2] > 0.7 * W) + 1 * (a[3] > 0.5 * H)
            if prefer and re.search(prefer, k, re.I):
                score += 10
            if best is None or score > best[0]:
                best = (score, k, l, f)
        if best is None and kind == "content" and ls:
            cand = [(k, l, guess_fields(l, kind, W, H)) for k, l in ls]
            cand = [c for c in cand if c[2]["title"] is not None]
            best = (0, *cand[0]) if cand else None
        if best is None or (kind != "content" and best[0] < 0):
            result[kind] = None
            continue
        _, k, l, f = best
        result[kind] = {"layout": k, **({} if kind == "closing" else f)}
        if kind == "content":
            result[kind]["area"] = guess_area(l, f, W, H)
    return result


def cmd_inspect(a):
    prs = open_template(a.template)
    W, H = prs.slide_width / EMU, prs.slide_height / EMU
    print(f"slide size {W:.3f} x {H:.3f} in; {len(prs.slides)} sample slides (they are dropped by 'apply')")
    where = {}
    for i, s in enumerate(prs.slides, 1):
        where.setdefault(id(s.slide_layout._element), []).append(i)
    colors = Counter()
    for mi, m in enumerate(prs.slide_masters, 1):
        theme = m.part.part_related_by(RT.THEME).blob.decode("utf8", "replace")
        fonts = {}
        for tag in ("majorFont", "minorFont"):
            blk = re.search(rf"<a:{tag}>(.*?)</a:{tag}>", theme, re.S)
            blk = blk.group(1) if blk else ""
            g = lambda t: (re.search(rf'<a:{t} typeface="([^"]*)"', blk) or [None, ""])[1]
            fonts[tag] = f"{g('latin') or '-'} / {g('ea') or '(system)'}"
        sch = re.findall(r"<a:(dk1|lt1|dk2|lt2|accent[1-6])>\s*<a:(?:srgbClr val|sysClr val=\"\w+\" lastClr)=\"(\w{6})", theme)
        print(f"master {mi}: headings {fonts['majorFont']}; body {fonts['minorFont']}; theme colors "
              + " ".join(f"{n}={c}" for n, c in sch))
    for k, l in layouts(prs):
        colors.update(e.get("val") for e in l._element.iter(qn("a:srgbClr")))
        print(f"\n[{k}] type={l._element.get('type', '-')} used by sample slides {where.get(id(l._element), '-')}")
        for p in l.placeholders:
            t = p.text_frame.text.replace("\n", " / ")[:50] if p.has_text_frame else ""
            print(f"    idx {p.placeholder_format.idx:<4} {ptype(p):<13} {box(p)} {font_size(p) or ''} {t!r}")
    if colors:
        print("\ncolors used in the layouts (often the real brand colors): " + " ".join(f"{c}x{n}" for c, n in colors.most_common(8)))
    m = suggest(prs, a.prefer)
    Path(a.map).write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"\nsuggested map -> {a.map}\n" + json.dumps(m, ensure_ascii=False, indent=2))
    print("\nCheck it against the template before running 'apply': export the template with thumbs.py and look at those layouts.")


# ---------- moving the content ----------
class Carrier:
    """Copies parts (pictures, videos, charts with their workbook) from one package into another."""

    def __init__(self, pkg):
        self.pkg, self.done, self.n = pkg, {}, 0

    def part(self, p, k):
        key = (id(p), round(k, 5) if "/charts/" in str(p.partname) else 0)
        if key in self.done:
            return self.done[key]
        self.n += 1
        d, name = str(p.partname).rsplit("/", 1)
        blob = p.blob
        if p.content_type.endswith("drawingml.chart+xml"):
            blob = re.sub(rb'(<a:(?:defRPr|rPr|endParaRPr)[^>]*? sz=")(\d+)"',
                          lambda m: m.group(1) + str(scaled_size(int(m.group(2)), k)).encode() + b'"', blob)
        new = Part(PackURI(f"{d}/rmd{self.n:03d}.{name.rsplit('.', 1)[-1]}"), p.content_type, self.pkg, blob)
        self.done[key] = new
        for rid, rel in p.rels.items():     # keep the ids: the blob refers to them
            if rel.is_external:
                new.rels._rels[rid] = _Relationship(new.partname.baseURI, rid, rel.reltype, "External", rel.target_ref)
            else:
                new.rels._rels[rid] = _Relationship(new.partname.baseURI, rid, rel.reltype, "Internal", self.part(rel.target_part, k))
        return new


def scaled_size(sz, k):
    return max(100, int(round(sz * k / 50.0)) * 50)     # nearest half point


def scale_shape(e, k, dx, dy):
    """x' = dx + k*x for positions, k*size for lengths and type."""
    for n in e.iter(qn("a:off")):
        n.set("x", str(round(dx + k * int(n.get("x")))))
        n.set("y", str(round(dy + k * int(n.get("y")))))
    for n in e.iter(qn("a:ext")):
        if n.get("cx") is not None:
            n.set("cx", str(round(k * int(n.get("cx")))))
            n.set("cy", str(round(k * int(n.get("cy")))))
    for tag, attrs in (("a:gridCol", ("w",)), ("a:tr", ("h",)), ("a:pPr", ("marL", "indent")),
                       ("a:bodyPr", ("lIns", "tIns", "rIns", "bIns")), ("a:tcPr", ("marL", "marR", "marT", "marB"))):
        for n in e.iter(qn(tag)):
            for at in attrs:
                if n.get(at):
                    n.set(at, str(round(k * int(n.get(at)))))
    for n in e.iter(qn("a:spcPts")):
        n.set("val", str(round(k * int(n.get("val")))))
    for tag in ("a:rPr", "a:endParaRPr", "a:defRPr"):
        for n in e.iter(qn(tag)):
            if n.get("sz"):
                n.set("sz", str(scaled_size(int(n.get("sz")), k)))


def theme_fonts(e):
    """Name the theme fonts on every run: a template's default text box may carry an unrelated East Asian font."""
    for r in e.iter(qn("a:r"), qn("a:fld")):
        rp = r.find(qn("a:rPr"))
        if rp is None:
            continue
        t = r.find(qn("a:t"))
        if t is not None and CJK.search(t.text or ""):
            rp.set("lang", "zh-TW")
            rp.set("altLang", "en-US")
        lat = rp.find(qn("a:latin"))
        face = lat.get("typeface") if lat is not None else "+mn-lt"
        if not face.startswith("+"):
            continue                        # an explicit font chosen in makeDeck({ fonts })
        for tag in ("a:latin", "a:ea", "a:cs"):
            for n in rp.findall(qn(tag)):
                rp.remove(n)
        after = next((c for c in rp if c.tag in (qn("a:sym"), qn("a:hlinkClick"), qn("a:hlinkMouseOver"), qn("a:rtl"), qn("a:extLst"))), None)
        for tag, suffix in (("a:latin", "lt"), ("a:ea", "ea"), ("a:cs", "cs")):
            c = rp.makeelement(qn(tag), {"typeface": face[:4] + suffix})
            rp.append(c) if after is None else after.addprevious(c)


def drop_sample_slides(prs):
    lst = prs.slides._sldIdLst
    for x in list(lst):
        prs.part.drop_rel(x.get(RNS + "id"))
        lst.remove(x)
    root = prs.part._element
    show = root.find(qn("p:custShowLst"))
    if show is not None:
        root.remove(show)
    ext = root.find(qn("p:extLst"))
    if ext is not None:                     # the section list points at the deleted slides
        for e in list(ext):
            if any(str(c.tag).endswith("}sectionLst") for c in e):
                ext.remove(e)
        if not len(ext):
            root.remove(ext)


def add_footer(slide, layout):
    """python-pptx does not copy slide number / footer placeholders; PowerPoint does."""
    for p in layout.placeholders:
        if ptype(p) == "SLIDE_NUMBER" or (ptype(p) == "FOOTER" and p.text_frame.text.strip()):
            slide.shapes._spTree.append(copy.deepcopy(p._element))


def cmd_apply(a):
    src, dst = Presentation(a.content), open_template(a.template)
    conf = json.loads(Path(a.map).read_text(encoding="utf8"))
    if Path(a.out).resolve() in (Path(a.template).resolve(), Path(a.content).resolve()):
        sys.exit("--out must be a new file: it would overwrite the template or the content deck")
    by_key = dict(layouts(dst))
    for kind in KINDS:
        c = conf.get(kind)
        if c is None:
            continue
        if c["layout"] not in by_key:
            sys.exit(f"map: layout {c['layout']!r} ({kind}) is not in this template. Run 'inspect' again.")
        have = {p.placeholder_format.idx for p in by_key[c["layout"]].placeholders}
        for f in FIELDS:
            if c.get(f) is not None and c[f] not in have:
                sys.exit(f"map: {kind}.{f} = {c[f]} is not a placeholder of {c['layout']!r}; it has {sorted(have)}")
    if not conf.get("content"):
        sys.exit("map: 'content' needs a layout")
    W, H = dst.slide_width / EMU, dst.slide_height / EMU
    drop_sample_slides(dst)
    carrier, warn, made = Carrier(dst.part.package), [], 0
    for i, s in enumerate(src.slides, 1):
        tpl = {x.name[4:]: x.text_frame.text for x in s.shapes if x.name.startswith("TPL_")}
        kind = tpl.pop("KIND", None)
        if kind is None:
            sys.exit(f"slide {i} has no template marks. Build the content with makeDeck(pptx, {{ template: true }}) "
                     "and create every slide with cover / lightSlide / darkSlide / section / closing.")
        c = conf.get(kind)
        if c is None and kind == "closing":
            warn.append(f"slide {i}: the map has no closing layout, slide skipped")
            continue
        if c is None:
            warn.append(f"slide {i}: the map has no {kind} layout, used the content layout")
            c, kind = conf["content"], "content"
        layout = by_key[c["layout"]]
        d = dst.slides.add_slide(layout)
        made += 1
        want = {f: tpl.get(f.upper()) for f in FIELDS}
        for f in ("presenter", "subtitle"):  # no placeholder for this field: share a neighbour
            if want[f] and c.get(f) is None:
                other = next((o for o in ("subtitle", "presenter") if o != f and c.get(o) is not None), None)
                if other:
                    want[other] = "｜".join(x for x in (want["subtitle"], want["presenter"]) if x)
                else:
                    warn.append(f"slide {i}: no placeholder for {f}, dropped: {want[f]!r}")
                want[f] = None
        fill = {c[f]: want[f] for f in FIELDS if c.get(f) is not None and want[f]}
        for ph in list(d.placeholders):
            t = fill.get(ph.placeholder_format.idx)
            if t:
                ph.text_frame.text = t
            else:
                ph._element.getparent().remove(ph._element)
        if kind == "content":
            if not want["title"]:
                warn.append(f"slide {i}: no title (use D.title on every content slide)")
            ax, ay, aw, ah = c["area"]
            k = min(aw / SRC_AREA[2], ah / SRC_AREA[3])
            dx, dy = (ax - k * SRC_AREA[0]) * EMU, (ay - k * SRC_AREA[1]) * EMU
        else:
            k = min(W / SRC_W, H / SRC_H)
            dx, dy = (W - k * SRC_W) / 2 * EMU, (H - k * SRC_H) / 2 * EMU
        rid = {}
        for x in s.shapes:
            if x.name.startswith("TPL_") or x.is_placeholder:
                continue
            e = copy.deepcopy(x._element)
            for n in e.iter():
                if not isinstance(n.tag, str):
                    continue
                for at, v in list(n.attrib.items()):
                    if not at.startswith(RNS) or not v:
                        continue
                    if v not in rid:
                        rel = s.part.rels[v]
                        if rel.is_external:
                            rid[v] = d.part.rels.get_or_add_ext_rel(rel.reltype, rel.target_ref)
                        elif rel.reltype == RT.SLIDE:
                            sys.exit(f"slide {i}: links to other slides are not supported; remove the link and add it in PowerPoint")
                        else:
                            rid[v] = d.part.rels._add_relationship(rel.reltype, carrier.part(rel.target_part, k))
                    n.set(at, rid[v])
            scale_shape(e, k, dx, dy)
            theme_fonts(e)
            d.shapes._spTree.append(e)
            for o in e.iter(qn("a:off")):
                if int(o.get("y")) > H * EMU or int(o.get("x")) > W * EMU or int(o.get("y")) < 0 or int(o.get("x")) < 0:
                    warn.append(f"slide {i}: {x.name!r} starts outside the slide")
                    break
            if kind == "content" and x.top is not None and (x.top + x.height) / EMU > SRC_AREA[1] + SRC_AREA[3] + 0.05:
                warn.append(f"slide {i}: {x.name!r} ends below y = {SRC_AREA[1] + SRC_AREA[3]:.2f}; it may touch the template's footer")
        if kind in ("content", "section"):
            add_footer(d, layout)
        for n, e in enumerate(d.shapes._spTree.iter(qn("p:cNvPr")), 1):
            e.set("id", str(n))
        if s.has_notes_slide and s.notes_slide.notes_text_frame.text.strip():
            d.notes_slide.notes_text_frame.text = s.notes_slide.notes_text_frame.text
        print(f"slide {made:>2}  {kind:<8} {c['layout']:<32} {want['title'] or ''}".replace("\x0b", " "))
    dst.core_properties.title = src.core_properties.title or ""
    dst.core_properties.author = src.core_properties.author or ""
    dst.save(a.out)
    for w in warn:
        print("warning:", w)
    print(f"wrote {a.out} ({made} slides on the template's own masters)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect", help="list layouts and write a suggested map")
    p.add_argument("template")
    p.add_argument("--map", default="template_map.json")
    p.add_argument("--prefer", default="", help="regex; favour these layouts when a template has several styles, e.g. Light")
    p.set_defaults(run=cmd_inspect)
    p = sub.add_parser("apply", help="build the final deck")
    p.add_argument("content")
    p.add_argument("--template", required=True)
    p.add_argument("--map", default="template_map.json")
    p.add_argument("--out", required=True)
    p.set_defaults(run=cmd_apply)
    a = ap.parse_args()
    a.run(a)


if __name__ == "__main__":
    main()
