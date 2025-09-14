import io
import base64
import tempfile
from pathlib import Path
import streamlit as st

import processor  # local module created from your original script

st.set_page_config(page_title="PDF 文本水印移除（实验版）", page_icon="🧹", layout="centered")

st.markdown("### PDF 文本水印移除 · 实验性工具")
st.caption("上传 PDF → 指定要匹配并移除的文本 → 本地处理 → 在线预览与下载。仅用于你有权编辑的文档。")

# Sidebar controls
with st.sidebar:
    default_target = getattr(processor, "TARGET", "中国大学MOOC")
    target = st.text_input("要匹配并移除的文本（区分大小写）", value=default_target)
    st.caption("提示：仅删除包含该文本的 *文字绘制* 操作；对图片或矢量路径水印无效。")
    size_limit_mb = st.number_input("单文件大小上限 (MB)", min_value=1, max_value=200, value=50, step=1)

uploaded = st.file_uploader("选择 PDF 文件", type=["pdf"])

def show_pdf_inline(pdf_bytes: bytes, height: int = 640):
    b64 = base64.b64encode(pdf_bytes).decode()
    html = f"""
    <iframe src="data:application/pdf;base64,{b64}" width="100%" height="{height}" type="application/pdf"></iframe>
    """
    st.components.v1.html(html, height=height + 10, scrolling=False)

if uploaded:
    if uploaded.size and uploaded.size > size_limit_mb * 1024 * 1024:
        st.error("文件过大，超过侧栏设置的大小上限。")
        st.stop()

    with tempfile.TemporaryDirectory() as td:
        in_path = Path(td) / uploaded.name
        in_path.write_bytes(uploaded.getvalue())

        # Derive output path by reusing your helper if present; else, default to *_remove.pdf
        if hasattr(processor, "derive_out_path"):
            out_path = processor.derive_out_path(in_path, tag="remove")
        else:
            out_path = Path(td) / (in_path.stem + "_remove.pdf")

        # Override target dynamically
        if hasattr(processor, "set_target"):
            processor.set_target(target)
        else:
            try:
                processor.TARGET = target  # fallback
            except Exception:
                pass

        try:
            with st.spinner("处理中…"):
                if hasattr(processor, "surgical_remove"):
                    info = processor.surgical_remove(in_path, out_path)
                else:
                    raise RuntimeError("processor.surgical_remove 未找到")
        except Exception as e:
            st.exception(e)
            st.stop()

        page_hits = info.get("page_hits", 0) if isinstance(info, dict) else None
        op_hits = info.get("op_hits", 0) if isinstance(info, dict) else None
        st.success(f"处理完成：命中过的页面数 = {page_hits}；删除的绘制操作数 = {op_hits}")

        out_bytes = out_path.read_bytes()
        st.markdown("#### 预览")
        show_pdf_inline(out_bytes)

        st.download_button(
            label="下载处理后的 PDF",
            data=out_bytes,
            file_name=out_path.name,
            mime="application/pdf"
        )

st.markdown("---")
st.caption("局限性：若文档缺失 ToUnicode 映射、或水印是图片/矢量路径，本工具不生效。")