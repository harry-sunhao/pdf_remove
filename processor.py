import re
import sys
from pathlib import Path
import pikepdf

TARGET = "中国大学MOOC"

# ---------- 基础工具 ----------
# --- Library glue: allow overriding TARGET dynamically ---
def set_target(text: str):
    """Set the global TARGET string used for matching/removal."""
    global TARGET
    TARGET = text
def decode_pdf_literal(s: str) -> bytes:
    """解 PDF 括号字串中的转义（\\( \\) \\\\ 以及八进制）。"""
    out = bytearray()
    i = 0
    while i < len(s):
        c = s[i]
        if c != '\\':
            out.append(ord(c)); i += 1; continue
        i += 1
        if i >= len(s): break
        c2 = s[i]
        if c2 in '()\\':
            out.append(ord(c2)); i += 1
        elif c2 in '01234567':
            j = i; octs = c2
            j += 1
            while j < len(s) and len(octs) < 3 and s[j] in '01234567':
                octs += s[j]; j += 1
            out.append(int(octs, 8)); i = j
        else:
            m = {'n':10,'r':13,'t':9,'b':8,'f':12}
            out.append(m.get(c2, ord(c2))); i += 1
    return bytes(out)

def parse_tounicode(stream_bytes: bytes):
    """
    极简 CMap 解析：支持 bfchar / bfrange
    返回： (map_dict, codeunit) 
      map_dict: {code(int): unicode_str}
      codeunit: 1 或 2（猜测每个代码单元字节数；常见为 2）
    """
    text = stream_bytes.decode('latin-1', errors='ignore')
    # 预判 codeunit：若出现 <0000> 这样的长度，多为2字节
    codeunit = 2 if re.search(r"<[0-9A-Fa-f]{4}>", text) else 1

    mapping = {}

    # bfchar: n 行，每行 "<src> <dst>"
    for sect in re.finditer(r"beginbfchar(.*?)endbfchar", text, re.DOTALL):
        body = sect.group(1)
        for m in re.finditer(r"<([0-9A-Fa-f\s]+)>\s+<([0-9A-Fa-f\s]+)>", body):
            src = int(re.sub(r"\s+","", m.group(1)), 16)
            dst_bytes = bytes.fromhex(re.sub(r"\s+","", m.group(2)))
            try:
                dst = dst_bytes.decode('utf-16-be')
            except Exception:
                try:
                    dst = dst_bytes.decode('utf-16-le')
                except Exception:
                    dst = dst_bytes.decode('latin-1','ignore')
            mapping[src] = dst

    # bfrange: "<start> <end> <dst>" 或 "<start> <end> [<d1> <d2> ...]"
    for sect in re.finditer(r"beginbfrange(.*?)endbfrange", text, re.DOTALL):
        body = sect.group(1)
        # 形式1：序列
        for m in re.finditer(r"<([0-9A-Fa-f\s]+)>\s+<([0-9A-Fa-f\s]+)>\s+\[([^\]]+)\]", body):
            start = int(re.sub(r"\s+","", m.group(1)), 16)
            end   = int(re.sub(r"\s+","", m.group(2)), 16)
            dlist = re.findall(r"<([0-9A-Fa-f\s]+)>", m.group(3))
            for i, dhex in enumerate(dlist):
                code = start + i
                if code > end: break
                dst_bytes = bytes.fromhex(re.sub(r"\s+","", dhex))
                try:
                    dst = dst_bytes.decode('utf-16-be')
                except Exception:
                    try:
                        dst = dst_bytes.decode('utf-16-le')
                    except Exception:
                        dst = dst_bytes.decode('latin-1','ignore')
                mapping[code] = dst
        # 形式2：连续递增
        for m in re.finditer(r"<([0-9A-Fa-f\s]+)>\s+<([0-9A-Fa-f\s]+)>\s+<([0-9A-Fa-f\s]+)>", body):
            start = int(re.sub(r"\s+","", m.group(1)), 16)
            end   = int(re.sub(r"\s+","", m.group(2)), 16)
            dst0b = bytes.fromhex(re.sub(r"\s+","", m.group(3)))
            # 目的值按 Unicode 递增（常见于拉丁；中文较少用，但保留）
            try:
                base = int.from_bytes(dst0b, "big")
            except Exception:
                continue
            for i, code in enumerate(range(start, end+1)):
                u = (base + i)
                try:
                    if u <= 0x10FFFF:
                        mapping[code] = chr(u)
                except Exception:
                    pass

    return mapping, codeunit

def load_page_fonts_and_maps(pdf, page):
    """返回 {font_resname: (mapping, codeunit)}；没有 ToUnicode 则给空映射"""
    res = page.obj.get("/Resources", pikepdf.Dictionary())
    fonts = res.get("/Font", pikepdf.Dictionary())
    out = {}
    for name, fref in fonts.items():
        try:
            touni = fref.get("/ToUnicode", None)
            if isinstance(touni, pikepdf.Stream):
                m, cu = parse_tounicode(touni.read_bytes())
            else:
                m, cu = {}, 2  # 没有 ToUnicode 时尝试 2 字节步长，但基本无解
            out[str(name)] = (m, cu)
        except Exception:
            out[str(name)] = ({}, 2)
    return out

def bytes_to_unicode(b: bytes, mapping: dict, codeunit: int) -> str:
    """用 ToUnicode 映射把字节转成 Unicode；按 2 或 1 字节步长切片。"""
    if not b:
        return ""
    s = []
    if codeunit == 2:
        # 双字节大端（Type0 + Identity-H 常见）
        for i in range(0, len(b), 2):
            if i+1 >= len(b): break
            code = (b[i] << 8) + b[i+1]
            ch = mapping.get(code)
            if ch is None:
                # 回退：直接尝试 utf-16-be 的片段（不可靠，但尽力）
                try:
                    ch = bytes([b[i], b[i+1]]).decode('utf-16-be')
                except Exception:
                    ch = ''
            s.append(ch)
    else:
        # 单字节编码
        for byt in b:
            ch = mapping.get(byt)
            if ch is None:
                try:
                    ch = bytes([byt]).decode('latin-1')
                except Exception:
                    ch = ''
            s.append(ch)
    return "".join(s)

# ---------- 内容流处理 ----------

BT_ET_RE   = re.compile(r"BT(.*?)ET", re.DOTALL)
TF_RE      = re.compile(r"/([A-Za-z0-9\.\-_]+)\s+([0-9]+(?:\.[0-9]+)?)\s+Tf")
LIT_TJ_RE  = re.compile(r"\((([^\\()]|\\.|\\\)|\\\()*)\)\s*Tj")
HEX_TJ_RE  = re.compile(r"<([0-9A-Fa-f\s]+)>\s*Tj")
TJ_ARR_RE  = re.compile(r"\[(.*?)\]\s*TJ", re.DOTALL)
ARR_ITEM_RE= re.compile(r"\((([^\\()]|\\.|\\\)|\\\()*)\)|<([0-9A-Fa-f\s]+)>|(-?\d+\.?\d*)")

def process_block(block: str, font_maps: dict) -> tuple[str, int]:
    """
    处理一个 BT…ET 文本块：跟踪当前字体，删除绘制出 TARGET 的 Tj/TJ。
    返回 (new_block, removed_count_in_block)
    """
    removed = 0
    # 我们要逐步扫描，遇到 Tf 更新“当前字体”
    pos = 0
    out = []
    current_font = None  # "/F1" 这样的资源名（不带斜杠）
    while pos < len(block):
        # 先看看是否有 Tf
        m_tf = TF_RE.search(block, pos)
        # 找下一个绘制（Tj 或 TJ）
        m_tj = LIT_TJ_RE.search(block, pos)
        m_hx = HEX_TJ_RE.search(block, pos)
        m_ta = TJ_ARR_RE.search(block, pos)

        # 取最靠前的事件位置
        candidates = [(m_tf, "tf"), (m_tj, "lit"), (m_hx, "hex"), (m_ta, "arr")]
        candidates = [(m, t) for (m, t) in candidates if m]
        if not candidates:
            out.append(block[pos:])
            break
        m_next, typ = min(candidates, key=lambda z: z[0].start())

        # 先把前面的原文抄过去
        out.append(block[pos:m_next.start()])

        if typ == "tf":
            # 更新当前字体
            fontname = m_next.group(1)  # 不带斜杠
            current_font = fontname
            out.append(block[m_next.start():m_next.end()])
            pos = m_next.end()
            continue

        # 需要有当前字体才能可靠映射；否则保留原样
        fmap, codeunit = font_maps.get("/" + current_font, ({}, 2)) if current_font else ({}, 2)

        if typ == "lit":
            raw = m_next.group(1)
            bs  = decode_pdf_literal(raw)
            uni = bytes_to_unicode(bs, fmap, codeunit)
            if TARGET in uni:
                # 删除这次绘制
                removed += 1
                pos = m_next.end()
                continue
            else:
                out.append(block[m_next.start():m_next.end()])
                pos = m_next.end()
                continue

        if typ == "hex":
            hexs = re.sub(r"\s+","", m_next.group(1))
            try:
                bs = bytes.fromhex(hexs)
            except Exception:
                bs = b""
            uni = bytes_to_unicode(bs, fmap, codeunit)
            if TARGET in uni:
                removed += 1
                pos = m_next.end()
                continue
            else:
                out.append(block[m_next.start():m_next.end()])
                pos = m_next.end()
                continue

        if typ == "arr":
            arr = m_next.group(1)
            # 把数组里的字符串项拼接（数字代表字距，忽略）
            parts = []
            for it in ARR_ITEM_RE.finditer(arr):
                lit = it.group(1)
                hx  = it.group(3)
                num = it.group(4)
                if lit is not None:
                    parts.append(bytes_to_unicode(decode_pdf_literal(lit), fmap, codeunit))
                elif hx is not None:
                    try:
                        parts.append(bytes_to_unicode(bytes.fromhex(re.sub(r"\s+","",hx)), fmap, codeunit))
                    except Exception:
                        parts.append("")
                else:
                    # 数字（字距调整），忽略
                    pass
            txt = "".join(parts)
            if TARGET in txt:
                removed += 1
                pos = m_next.end()
                continue
            else:
                out.append(block[m_next.start():m_next.end()])
                pos = m_next.end()
                continue

    return ("".join(out), removed)

def surgical_remove(in_pdf: Path, out_pdf: Path) -> dict:
    with pikepdf.open(in_pdf) as pdf:
        total_blocks_hit = 0
        page_hits = 0
        for page in pdf.pages:
            # 构建当前页字体映射
            font_maps = load_page_fonts_and_maps(pdf, page)  # key 形如 "/F1"
            contents = page.obj.get("/Contents", None)
            if contents is None:
                continue
            if isinstance(contents, pikepdf.Array):
                data = b"\n".join([c.read_bytes() for c in contents])
            else:
                data = contents.read_bytes()
            s = data.decode("latin-1", errors="ignore")

            # 在 BT…ET 内处理
            def repl(m):
                nonlocal total_blocks_hit, page_hits
                inner = m.group(1)
                new_inner, removed = process_block(inner, font_maps)
                if removed:
                    total_blocks_hit += removed
                    page_hits += 1
                return "BT" + new_inner + "ET"

            new_s = BT_ET_RE.sub(repl, s)

            if new_s != s:
                page.obj["/Contents"] = pikepdf.Stream(pdf, new_s.encode("latin-1", errors="ignore"))

        pdf.save(out_pdf)
        return {"page_hits": page_hits, "op_hits": total_blocks_hit}

def derive_out_path(in_path: Path, tag: str = "remove") -> Path:
    """
    依据输入文件名生成输出路径：
    - a.pdf -> a.remove.pdf
    - a.PDF -> a.remove.PDF（保留原扩展大小写）
    - 无扩展名 -> 原名.remove.pdf
    若已存在则追加 (1), (2), ...
    """
    name = in_path.name
    suffix = in_path.suffix  # 包含点
    if suffix.lower() == ".pdf":
        candidate = in_path.with_name(f"{in_path.stem}.{tag}{suffix}")
    else:
        candidate = in_path.with_name(f"{name}.{tag}.pdf")

    if not candidate.exists():
        return candidate

    # 防止覆盖，自动编号
    i = 1
    while True:
        if suffix.lower() == ".pdf":
            p = in_path.with_name(f"{in_path.stem}.{tag}({i}){suffix}")
        else:
            p = in_path.with_name(f"{name}.{tag}({i}).pdf")
        if not p.exists():
            return p
        i += 1

def main():
    if len(sys.argv) < 2:
        print("用法: python remove_watermark.py 输入.pdf")
        sys.exit(1)

    in_path = Path(sys.argv[1])
    if not in_path.exists():
        print(f"找不到输入文件：{in_path}")
        sys.exit(2)

    out_path = derive_out_path(in_path, tag="remove")
    info = surgical_remove(in_path, out_path)
    print(f"处理完成：命中过的页面数={info['page_hits']}，删除的绘制操作数={info['op_hits']}")
    print(f"已保存：{out_path}")

