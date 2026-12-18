"""agent-sandbox：让 manim 的 Tex / MathTex 直接支持中文和常见 Unicode 数学符号。

manim 启动时会加载 entry point 组 "manim.plugins" 里的所有模块（manim/plugins/plugins_flags.py），
本模块借此把全局默认的 TeX 模板换成下面这个：
- 编译器 xelatex，输出 .xdv：不能用 .pdf，MathTex 分段（"a", "=", "b"）、上色、TransformMatchingTex
  靠的是 \\special{dvisvgm:raw ...} 标记，只有 DVI/XDV 才带得过去
- xeCJK 排中文，字体用文泉驿微米黑，和 Text(..., font="WenQuanYi Micro Hei") 一致。用的是构建时生成的副本
  （去掉了竖排度量表 vhea/vmtx）：Debian 12 的 dvisvgm 3.0.3 处理 xdv 时会按竖排度量把每个汉字往下挪半个字高
- 公式里的汉字和全角标点自动包进 \\text{}：数学模式里的汉字 xeCJK 不管，会被静默丢掉
- 常见数学符号（≠ − × ÷ ≤ ≥ …）用 newunicodechar 映射成对应命令，原来的 pdfLaTeX 遇到它们会报错

脚本里自己设置 config.tex_template 或传 tex_template= 时，以脚本为准。
"""

from __future__ import annotations

import re

from manim import config
from manim.utils.tex import TexTemplate

FONT_DIR = "/opt/manim-zh-tex/fonts/"
FONT_FILE = "WQYMicroHei-TeX.ttf"

# 数学模式里会被丢掉的字符：CJK 部首、标点、假名、汉字、兼容汉字、竖排/全角标点，以及中文引号、省略号、破折号
CJK_RUN = re.compile(
    "[⺀-⿿　-〿぀-ヿ㐀-䶿一-鿿"
    "豈-﫿︰-﹏＀-￯—‘’“”…]+"
)

SYMBOLS = {
    "≠": r"\neq", "−": "-", "×": r"\times", "÷": r"\div", "±": r"\pm", "∓": r"\mp",
    "≤": r"\leq", "≥": r"\geq", "≈": r"\approx", "≡": r"\equiv", "∞": r"\infty",
    "·": r"\cdot", "°": r"^{\circ}", "∠": r"\angle", "⊥": r"\perp", "∥": r"\parallel",
    "△": r"\triangle", "∵": r"\because", "∴": r"\therefore", "→": r"\rightarrow",
    "⇒": r"\Rightarrow", "⇔": r"\Leftrightarrow", "∈": r"\in", "∉": r"\notin",
    "∪": r"\cup", "∩": r"\cap", "⊂": r"\subset", "⊆": r"\subseteq", "∅": r"\varnothing",
    "√": r"\surd", "π": r"\pi", "α": r"\alpha", "β": r"\beta", "γ": r"\gamma",
    "θ": r"\theta", "λ": r"\lambda", "μ": r"\mu", "ω": r"\omega", "Δ": r"\Delta",
    "∑": r"\sum", "∫": r"\int", "′": "'", "²": "^{2}", "³": "^{3}",
}

PREAMBLE = "\n".join([
    r"\usepackage{amsmath}",
    r"\usepackage{amssymb}",
    r"\usepackage{xeCJK}",
    rf"\setCJKmainfont{{{FONT_FILE}}}[Path={FONT_DIR}]",
    rf"\setCJKsansfont{{{FONT_FILE}}}[Path={FONT_DIR}]",
    rf"\setCJKmonofont{{{FONT_FILE}}}[Path={FONT_DIR}]",
    r"\usepackage{newunicodechar}",
    *(rf"\newunicodechar{{{k}}}{{\ensuremath{{{v}}}}}" for k, v in SYMBOLS.items()),
])


def wrap_cjk(expression: str) -> str:
    r"""把连续的汉字和全角标点包进 \text{}；已经在 \text{} 里的再包一层也没关系。"""
    return CJK_RUN.sub(lambda m: rf"\text{{{m.group(0)}}}", expression)


class ZhTexTemplate(TexTemplate):
    def get_texcode_for_expression(self, expression: str) -> str:
        return super().get_texcode_for_expression(wrap_cjk(expression))

    def get_texcode_for_expression_in_env(self, expression: str, environment: str) -> str:
        return super().get_texcode_for_expression_in_env(wrap_cjk(expression), environment)


def _keep_tex_template_in_copies() -> None:
    """manim 0.22 的 ManimConfig.__deepcopy__ 只拷贝 _d，不拷贝 _tex_template。

    `manim script.py A B C` 每渲染一个场景都包一层 tempconfig({})：先 config.copy() 备份，渲染完
    config.update(备份) 还原。备份里没有模板，取值时就新建一个默认的 pdfLaTeX TexTemplate，
    还原后从第二个场景起公式又用 pdfLaTeX 编译，汉字报 "LaTeX Error: Unicode character"。
    这里让拷贝带上模板（深拷贝，场景里改模板不会影响别的场景），脚本自己设的模板同样受益。
    """
    import copy

    from manim._config.utils import ManimConfig

    original = ManimConfig.__deepcopy__
    if getattr(original, "_keeps_tex_template", False):
        return

    def __deepcopy__(self, memo):
        c = original(self, memo)
        template = getattr(self, "_tex_template", None)
        if template is not None:
            c._tex_template = copy.deepcopy(template, memo)
        return c

    __deepcopy__._keeps_tex_template = True
    ManimConfig.__deepcopy__ = __deepcopy__


_keep_tex_template_in_copies()

config.tex_template = ZhTexTemplate(
    tex_compiler="xelatex",
    output_format=".xdv",
    preamble=PREAMBLE,
)
