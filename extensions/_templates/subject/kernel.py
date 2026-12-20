# -*- coding: utf-8 -*-
"""扩展学科内核模板：实现 op，CLI 交给 SubjectKernel.main。"""
import sys

from kernel_api import SpecError, SubjectKernel

kernel = SubjectKernel("example_subject", "示例学科内核")


@kernel.op(
    "rect_modulus",
    summary="矩形截面抗弯模量",
    params="b, h（米）",
    fields=("b", "h"),
    example={"b": 0.1, "h": 0.2},
)
def rect_modulus(spec, result):
    try:
        b = float(spec["b"])
        h = float(spec["h"])
    except Exception:
        raise SpecError("b 和 h 必须是数字", "例：b=0.1, h=0.2")
    if b <= 0 or h <= 0:
        raise SpecError("b/h 必须为正", "矩形截面宽度和高度都要 > 0")
    w = b * h * h / 6.0
    result.data = {"W": w, "area": b * h}
    result.step("W = b*h^2/6")
    result.check("正数", w > 0, "W=%.6g" % w)
    result.summary = "W=%.6g m^3" % w
    return result


def main(argv):
    return kernel.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
