# -*- coding: utf-8 -*-
"""国标知识库查询服务。

三层能力：
  ① 查表   —— 这个符号/标记/条款是什么（知识库本身的检索）
  ② 解析   —— 把图纸上的标记拆成语义（M10 → 普通螺纹 M、公称直径 10）
  ③ 判定   —— 带公差的值能不能用（Φ20±0.1 → 允许范围 19.9~20.1）

为什么不只做 ①：图纸上写的是 `M20×2LH—6H`、`Φ20±0.1`、`▽17`，
链路需要的是拆开的语义，不是一条解释。没有 ② ③，知识库就只是个字典。

用法：
    from kb import KB
    kb = KB()
    kb.symbol("Φ")                 # 按字符
    kb.symbol("直径")              # 按中文名
    kb.thread("M20×2LH—6H")        # 解析螺纹标记
    kb.it(20, "IT7")               # IT 值（μm）
    kb.clause("4458.4", "4.1")     # 条款
"""
import json
import os
import re
from bisect import bisect_right

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
LIB = os.path.join(ROOT, "docs", "04-国标知识库")


class KBError(KeyError):
    pass


class KB:
    def __init__(self, lib=None):
        self.lib = lib or LIB
        self._sym = self._load("symbols.json")["symbols"]
        self._con = self._load("conventions.json")["entries"]
        self._tm = self._load(os.path.join("tables", "thread_marks.json"))
        self._it = self._load(os.path.join("tables", "it_tolerance.json"))
        # 储备条目（正文条款底账）：可能尚未生成，缺了不影响符号/画法查询
        try:
            self._reserve = self._load("reserve.json").get("entries") or {}
        except KBError:
            self._reserve = {}
        self._cl_idx = self._load("clauses_index.json")
        # 表面光洁度等级表（∇1~∇14 → Ra/特征/工艺/应用）——可选文件，缺了不影响
        try:
            self._sf = self._load(os.path.join("tables", "surface_finish_grades.json"))
        except KBError:
            self._sf = {}
        self._pg_idx = self._load(os.path.join("pages", "_index.json"))
        # 符号反查表：canonical / alias / cn_name / key → key
        self._sym_map = {}
        for k, v in self._sym.items():
            for t in [v.get("canonical")] + list(v.get("aliases") or []) + [v.get("cn_name"), k]:
                if t:
                    self._sym_map.setdefault(str(t), []).append(k)
        # IT 尺寸段边界（"18~30" → 18, 30）
        self._it_bounds = []
        for seg in self._it["rows"]:
            if "~" in seg:
                a, b = seg.split("~")
                self._it_bounds.append((seg, a, b))

    def _load(self, rel):
        p = os.path.join(self.lib, rel)
        if not os.path.exists(p):
            raise KBError("知识库文件缺失: %s" % p)
        return json.load(open(p, encoding="utf-8"))

    # ---------------- ① 符号 ----------------
    def symbol(self, q, domain=None):
        """按 canonical / alias / 中文名 / key 查符号。返回 list（同形可能多个）。"""
        q = str(q).strip()
        keys = self._sym_map.get(q, [])
        if not keys:
            # 中文包含匹配（"直径" → 直径；"球直径" 也命中）
            keys = [k for k, v in self._sym.items()
                    if q and (q in (v.get("cn_name") or "") or q in k)]
        out = [self._sym[k] | {"key": k} for k in dict.fromkeys(keys)]
        if domain:
            out = [s for s in out if s.get("domain") == domain]
        return out

    def symbols(self, domain=None):
        return [v | {"key": k} for k, v in self._sym.items()
                if not domain or v.get("domain") == domain]

    # ---------------- ①b 语义解释（看懂层） ----------------
    def explain(self, token, item=None, items=None):
        """把读到的字符翻译成「这是什么」。**只解释，不决策。**

        依据 symbols.json（64 条）+ 内置补充记号；形位框按 GB/T 1182 表2/表3 语法拆。
        查不到就标 unknown，不编。
        """
        from . import semantic
        return semantic.explain(self, token, item, items)

    def describe(self, token, target=None):
        """中文语义描述：这条读数在图上是什么意思（⌖→位置度、Ⓜ→最大实体要求、▽N→表面结构）。
        target: 这条标注作用的实体（如「下方圆孔」）→ 结尾输出「作用于：…」。"""
        from . import semantic
        return semantic.describe(token, self, target=target)

    def frame(self, token):
        """单独拆形位公差框（不解释、只给结构）。"""
        from . import semantic
        return semantic.parse_frame(token)

    def surface_grade(self, n):
        """旧国标光洁度等级 n（1~14）→ {ra, feature, process, application}。查无 → None。"""
        try:
            n = int(n)
        except (TypeError, ValueError):
            return None
        for g in (self._sf or {}).get("grades") or []:
            if g.get("grade") == n:
                return g
        return None

    def stats(self):
        """知识库规模（给探针/健康检查用）。"""
        return {
            "surface_grades": len((self._sf or {}).get("grades") or []),
            "symbols": len(self._sym),
            "conventions": len(self._con),
            "reserve": len(self._reserve),
            "thread_marks": len((self._tm or {}).get("marks") or {}),
            "clauses": len(self._cl_idx or {}),
            "total": len(self._sym) + len(self._con) + len(self._reserve),
        }

    # ---------------- ② 螺纹标记 ----------------
    def thread(self, text):
        """解析螺纹标记。`M20×2LH—6H` / `G1/2` / `Tr40×7` / `NPT3/8-LH` / `Rc1½`。

        返回 {code, cn_name, size, pitch, lh, tol_class, raw}，识别不出 → None。
        """
        s = str(text).strip().replace("—", "-").replace("－", "-")
        # 代号：NPT / ZM 两字母优先，再单字母
        m = re.match(r"^(NPT|ZM|Rp|Rc|Tr|G|R|M|S|B)\s*(.+)$", s)
        if not m:
            return None
        code, rest = m.group(1), m.group(2).strip()
        if code not in self._tm["marks"]:
            return None
        out = {"code": code, "cn_name": self._tm["marks"][code]["cn_name"],
               "std": self._tm["marks"][code]["std"], "raw": s,
               "size": None, "pitch": None, "lh": False, "tol_class": None}
        # 左旋
        if "LH" in rest.upper():
            out["lh"] = True
            rest = re.sub(r"LH", "", rest, flags=re.I)
        # 公差带（M/G/Tr 后面跟 5g6g、6H 这种）
        mt = re.search(r"(\d[a-zA-Z](?:\d[a-zA-Z])?|[A-Z]{1,2}\d?)\s*$", rest)
        if mt and re.search(r"\d", mt.group(1)):
            out["tol_class"] = mt.group(1)
            rest = rest[:mt.start()].strip()
        # 公称直径 / 规格
        # 分数规格（1/2、3/8、1½）必须排在单数字前面，否则 G1/2 会被吃成 "1"
        md = re.match(r"^(\d+/\d+|\d+[½¼¾⅛]|\d+(?:\.\d+)?)", rest.strip(" ×xX*"))
        if md:
            out["size"] = md.group(1)
        # 螺距
        mp = re.search(r"[×xX*]\s*(\d+(?:\.\d+)?)", rest)
        if mp:
            out["pitch"] = mp.group(1)
        return out

    def thread_codes(self):
        return [{"code": k, "cn_name": v["cn_name"], "std": v["std"]}
                for k, v in self._tm["marks"].items()]

    # ---------------- ③ IT 公差 ----------------
    def it(self, size, grade, unit="um"):
        """查 IT 值。size 单位 mm，grade 如 "IT7"。

        注意原表单位不统一：IT01~IT11 是 μm，IT12 往下是 mm（0.1/0.14/0.25…）。
        本方法统一转成 μm 返回，并给出 raw/raw_unit 便于核对。
        """
        g = str(grade).upper().replace(" ", "")
        if not g.startswith("IT"):
            g = "IT" + g
        if g not in self._it["levels"]:
            raise KBError("无此等级: %s" % grade)
        size = float(size)
        for seg, a, b in self._it_bounds:
            lo = 0.0 if (not a or not a.replace(".", "").isdigit()) else float(a)
            hi = 1e9 if (not b or not b.replace(".", "").isdigit()) else float(b)
            if lo <= size <= hi:
                raw = self._it["rows"][seg][g]
                # IT12 之后原表单位是 mm
                raw_unit = "mm" if g not in ("IT01", "IT0", "IT1", "IT2", "IT3",
                                             "IT4", "IT5", "IT6", "IT7", "IT8",
                                             "IT9", "IT10", "IT11") else "um"
                um = raw * 1000 if raw_unit == "mm" else raw
                return {"size": size, "grade": g, "segment": seg, "raw": raw,
                        "raw_unit": raw_unit, "um": um,
                        "mm": um / 1000.0, "source": self._it["table"]}
        raise KBError("尺寸 %s 超出表1 范围（0~500mm）" % size)

    # ---------------- ③b 未注公差（GB/T 1804） ----------------
    def general_tol(self, size, grade="m"):
        """GB/T 1804-2000 未注公差查表。

        注意：这张表的数值**不在 PDF 文本层里**（矢量轮廓），是从 600dpi 渲染图 OCR 出来的，
        已逐格与标准值核对。grade 取 f(精密)/m(中等)/c(粗糙)/v(最粗)。
        """
        f = os.path.join(self.lib, "tables", "gt1804.json")
        if not os.path.exists(f):
            raise KBError("GB/T 1804 表未提取: %s" % f)
        d = json.load(open(f, encoding="utf-8"))
        g = {"精密": "f", "中等": "m", "粗糙": "c", "最粗": "v"}.get(grade, grade)
        g = str(g).lower()[0]
        if g not in "fmcv":
            raise KBError("等级只能是 f/m/c/v，收到 %s" % grade)
        rows = d["table1_linear"]["rows"]
        segs, data = None, {}
        for r in rows:
            label = (r[0] or "").strip()
            if label.startswith("0.5~3"):
                segs = [x.strip() for x in r]
                # 末格常粘连：">1 000~2 000>2 000~4 000" 拆成两段
                fixed = []
                for x in segs:
                    parts = re.findall(r"(?:>)?[\d.\s]+~[\d.\s]+", x)
                    fixed.extend([q.strip() for q in parts] or [x])
                segs = fixed
            elif re.match(r"^(精密|中等|粗糙|最粗)", label):
                key = {"精密": "f", "中等": "m", "粗糙": "c", "最粗": "v"}[label[:2]]
                data[key] = [x.strip() for x in r[1:]]
        if not segs or g not in data:
            raise KBError("GB/T 1804 表结构解析失败（segs=%s）" % bool(segs))
        # segs 首列是 "0.5~3"，后 7 个是 ">3~6" 等；值列从 segs[0] 起对齐
        size = float(size)
        vals = data[g]
        for i, sgm in enumerate(segs):
            m = re.match(r"^(?:>)?([\d.\s]+)~([\d.\s]+)$", sgm)
            if not m:
                continue
            lo = float(m.group(1).replace(" ", "") or 0)
            hi = float(m.group(2).replace(" ", ""))
            if lo < size <= hi or (i == 0 and size <= hi):
                v = vals[i] if i < len(vals) else ""
                if not v or v in ("—", "-"):
                    return {"size": size, "grade": g, "segment": sgm,
                            "deviation": None, "note": "该段无规定值（标准为「—」）"}
                return {"size": size, "grade": g, "segment": sgm,
                        "deviation": v, "source": "GB/T 1804-2000 表1"}
        raise KBError("尺寸 %s 超出 GB/T 1804 表1 范围（0.5~4000mm）" % size)

    # ---------------- ④ 条款 / 规约 / 页级 ----------------
    def convention(self, code):
        e = self._con.get(code) or next(
            (v for v in self._con.values() if v["code"] == code), None)
        if not e:
            raise KBError("无此规约: %s" % code)
        return e

    def conventions(self, std=None):
        return [v for v in self._con.values() if not std or std in v["std"]]

    def _cl_file(self, std):
        key = re.sub(r"[^\d]+", "", str(std).replace("GB/T", ""))
        for meta in self._cl_idx["standards"].values():
            if key and key in re.sub(r"[^\d]+", "", meta["std"].replace("GB/T", "")):
                return os.path.join(self.lib, "clauses", meta["file"]), meta
        return None, None

    def clause(self, std, no=None):
        """查条款。std 可写 "4458.4" / "GB/T 4458.4-2003"。no 为空则返回全部。"""
        f, meta = self._cl_file(std)
        if not f or not os.path.exists(f):
            raise KBError("无此标准条款库: %s" % std)
        d = json.load(open(f, encoding="utf-8"))
        if d.get("clause_quality") == "void":
            raise KBError("%s 的条款库已标废（%s），请用 pages() 页级查询"
                          % (d["std"], d.get("clause_note")))
        if no is None:
            return d["clauses"]
        no = str(no)
        hit = [c for c in d["clauses"] if c["no"] == no]
        if not hit:
            hit = [c for c in d["clauses"] if c["no"].startswith(no + ".")]
        if not hit:
            raise KBError("找不到条款 %s §%s" % (d["std"], no))
        return hit

    def page(self, std, page=None):
        """页级查询（条款切不准的标准用它）。"""
        key = re.sub(r"[^\d]+", "", str(std).replace("GB/T", ""))
        for meta in self._pg_idx["standards"]:
            full = re.sub(r"[^\d]+", "", meta["std"].replace("GB/T", ""))
            if key and key in full:
                # 文件名是「标准号+年份」（11822018.json），不是纯 1182
                f = os.path.join(self.lib, "pages", full + ".json")
                if not os.path.exists(f):
                    raise KBError("页级索引缺失: %s" % f)
                d = json.load(open(f, encoding="utf-8"))
                if page is None:
                    return d["records"]
                hit = [r for r in d["records"] if r.get("page") == int(page)]
                return hit or (_ for _ in ()).throw(KBError("无第 %s 页" % page))
        raise KBError("无此标准的页级索引: %s" % std)

    # ---------------- ⑤ 全文检索 ----------------
    def search(self, kw, limit=20, kinds=("symbol", "convention", "clause")):
        """跨符号/规约/条款搜关键词。返回 [{kind, hit, where}]"""
        out = []
        if "symbol" in kinds:
            for s in self.symbols():
                if kw in (s.get("cn_name") or "") or kw in (s.get("geometry") or ""):
                    out.append({"kind": "symbol", "id": s["key"],
                                "text": "%s %s" % (s["cn_name"], s["canonical"]),
                                "where": s["source"]["std"]})
        if "convention" in kinds:
            for c in self._con.values():
                blob = "%s %s %s" % (c["title"], c.get("summary") or "", c["std"])
                if kw in blob:
                    out.append({"kind": "convention", "id": c["code"],
                                "text": c["title"], "where": "%s p%s" % (
                                    c["std"], ",".join(map(str, c["pages"])))})
        if "clause" in kinds:
            for meta in self._cl_idx["standards"].values():
                if meta["clause_quality"] == "void":
                    continue
                f = os.path.join(self.lib, "clauses", meta["file"])
                if not os.path.exists(f):
                    continue
                for c in json.load(open(f, encoding="utf-8"))["clauses"]:
                    if kw in (c["title"] or "") or kw in (c["text"] or ""):
                        out.append({"kind": "clause", "id": "%s §%s" % (meta["std"], c["no"]),
                                    "text": (c["title"] or "")[:60],
                                    "where": "p%s" % c.get("page")})
                        if len(out) >= limit:
                            return out
        return out[:limit]


# ---------------- 单例（链路里反复调用 must_have 零 IO） ----------------
_KB_INSTANCE = None


def get_kb(lib=None):
    """进程内单例。首次调用加载（实测 1.7ms / 209 条），之后零 IO。"""
    global _KB_INSTANCE
    if _KB_INSTANCE is None or (lib and lib != _KB_INSTANCE.lib):
        _KB_INSTANCE = KB(lib)
    return _KB_INSTANCE
