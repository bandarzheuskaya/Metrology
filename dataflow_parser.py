# -*- coding: utf-8 -*-
"""
Парсер метрик сложности потока данных для программ на Kotlin.
Считает: спен каждого идентификатора и суммарный спен программы (аналог табл. 8),
         полную метрику Чепина и метрику Чепина ввода/вывода (аналог табл. 9).

Запуск:  python dataflow_parser.py [файл.kt]        - графический интерфейс (по умолчанию grades.kt)
         python dataflow_parser.py --cli файл.kt    - вывод в консоль
"""

import os
import re
import sys
from collections import namedtuple
from dataclasses import dataclass

# ---------------------------------------------------------------- настройки
A1, A2, A3, A4 = 1, 2, 3, 0.5  # весовые коэффициенты метрики Чепина
GLOBAL = "global"
INPUT_FUNCS = {
    "readLine",
    "readln",
    "readlnOrNull",
    "readLineOrNull",
    "nextInt",
    "nextDouble",
    "nextLine",
    "next",
    "nextLong",
    "nextFloat",
    "nextBoolean",
}
OUTPUT_FUNCS = {"print", "println"}
KEYWORDS = {
    "fun",
    "val",
    "var",
    "if",
    "else",
    "while",
    "do",
    "for",
    "in",
    "when",
    "return",
    "break",
    "continue",
    "class",
    "object",
    "interface",
    "true",
    "false",
    "null",
    "is",
    "as",
    "try",
    "catch",
    "finally",
    "throw",
    "package",
    "import",
    "this",
    "super",
}
OPS = [
    "===",
    "!==",
    "->",
    "::",
    "?.",
    "?:",
    "!!",
    "==",
    "!=",
    "<=",
    ">=",
    "&&",
    "||",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "++",
    "--",
    "..",
]
ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%="}
PARAM_PREV = {"(", ",", "vararg", "val", "var", "crossinline", "noinline"}

Token = namedtuple("Token", "kind text line")
SENT = Token("OP", "", 0)


# ---------------------------------------------------------------- лексер
def tokenize(src):
    toks, i, line, n = [], 0, 1, len(src)

    def add(kind, text, ln=None):
        toks.append(Token(kind, text, line if ln is None else ln))

    def string_body(body):
        """STR-токен + идентификаторы из шаблонов $name и ${expr}"""
        add("STR", '"..."')
        pos = 0
        while pos < len(body):
            m = re.compile(r"\$(\{)|\$([A-Za-z_]\w*)").search(body, pos)
            if not m:
                break
            if m.group(2):
                add("ID", m.group(2))
                add("STR", '"..."')
                pos = m.end()
            else:
                depth, k = 1, m.end()
                while k < len(body) and depth:
                    depth += (body[k] == "{") - (body[k] == "}")
                    k += 1
                for t in tokenize(body[m.end() : k - 1]):
                    add(t.kind, t.text)
                add("STR", '"..."')
                pos = k

    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c.isspace():
            i += 1
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            line += src.count("\n", i, j)
            i = j
            continue
        if src.startswith('"""', i):
            j = src.find('"""', i + 3)
            j = n if j < 0 else j + 3
            string_body(src[i + 3 : max(j - 3, i + 3)])
            line += src.count("\n", i, j)
            i = j
            continue
        if c == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            string_body(src[i + 1 : j])
            i = j + 1
            continue
        if c == "'":
            j = i + 1
            while j < n and src[j] != "'":
                j += 2 if src[j] == "\\" else 1
            add("STR", "'c'")
            i = j + 1
            continue
        m = re.compile(r"\d[\d_]*(\.\d+)?([eE][+-]?\d+)?[fFLuU]*").match(src, i)
        if m:
            add("NUM", m.group())
            i = m.end()
            continue
        m = re.compile(r"[^\W\d]\w*").match(src, i)
        if m:
            add("KW" if m.group() in KEYWORDS else "ID", m.group())
            i = m.end()
            continue
        for op in OPS:
            if src.startswith(op, i):
                add("OP", op)
                i += len(op)
                break
        else:
            add("OP", c)
            i += 1
    return toks


# ---------------------------------------------------------------- структуры
@dataclass
class Var:
    name: str
    scope: str
    first_idx: int
    kind: str  # const / val / var / параметр / параметр лямбды / переменная цикла
    occ: int = 0  # число появлений в тексте (с объявлением)
    reads: int = 0
    init_other: bool = (
        False  # создаётся внутри программы (инициализатор не с клавиатуры)
    )
    assign_other: bool = False
    from_input: bool = False  # значение вводится с клавиатуры
    is_param: bool = False
    ctrl: bool = False  # участвует в управлении (условия if/while/for/when)
    out: bool = False  # стоит в списке вывода print/println
    lines: list = None  # номера строк вхождений

    @property
    def spen(self):
        return max(self.occ - 1, 0)

    @property
    def modified(self):
        return self.init_other or self.assign_other

    @property
    def in_io(self):
        return self.from_input or self.out

    @property
    def group(self):
        if self.reads == 0:
            return "T"  # не используется
        if self.ctrl:
            return "C"  # управляющая
        if self.from_input and not self.modified:
            return "P"  # введена с клавиатуры и не изменяется
        return "M"  # всё остальное: создаётся/изменяется внутри программы

    @property
    def label(self):
        return self.name if self.scope == GLOBAL else f"{self.name} [{self.scope}]"

    @property
    def header(self):
        return f"{self.name}\n({'глоб.' if self.scope == GLOBAL else self.scope})"

    def reason(self):
        r = []
        if self.is_param:
            r.append("параметр подпрограммы")
        if self.from_input:
            r.append("вводится с клавиатуры")
        if self.init_other:
            r.append("создаётся внутри программы")
        if self.assign_other:
            r.append("изменяется")
        if self.ctrl:
            r.append("участвует в управлении")
        if self.reads == 0:
            r.append("нигде не используется")
        if self.out:
            r.append("выводится")
        return ", ".join(r)


# ---------------------------------------------------------------- разбор структуры
def find_close(toks, i):
    pairs = {"(": ")", "{": "}", "[": "]"}
    o, c = toks[i].text, pairs[toks[i].text]
    depth = 0
    for j in range(i, len(toks)):
        t = toks[j].text
        if toks[j].kind == "OP":
            if t == o:
                depth += 1
            elif t == c:
                depth -= 1
                if depth == 0:
                    return j
    return len(toks) - 1


def find_functions(toks, n):
    """Возвращает [(имя, начало, конец, [индексы параметров])] для функций верхнего уровня."""
    funcs, i, used = [], 0, {}
    while i < n:
        t = toks[i]
        if t.kind == "KW" and t.text == "fun":
            j = i + 1
            while (
                toks[j].text != "(" and j < n
            ):  # имя (возможен тип-получатель Type.name)
                j += 1
            name = toks[j - 1].text
            close = find_close(toks, j)
            params = []
            depth = 0
            for k in range(j, close + 1):
                tx = toks[k].text
                if toks[k].kind == "OP" and tx in "([{":
                    depth += 1
                elif toks[k].kind == "OP" and tx in ")]}":
                    depth -= 1
                elif (
                    depth == 1
                    and toks[k].kind == "ID"
                    and toks[k + 1].text == ":"
                    and toks[k - 1].text in PARAM_PREV
                ):
                    params.append(k)
            k = close + 1
            while k < n and toks[k].text not in ("{", "="):
                k = find_close(toks, k) + 1 if toks[k].text == "(" else k + 1
            if k < n and toks[k].text == "{":
                end = find_close(toks, k)
            else:
                m, depth = k + 1, 0
                while m < n:
                    tx = toks[m].text
                    if toks[m].kind == "OP" and tx in "([{":
                        depth += 1
                    elif toks[m].kind == "OP" and tx in ")]}":
                        depth -= 1
                    elif (
                        depth == 0
                        and toks[m].kind in ("KW", "ID")
                        and tx
                        in (
                            "fun",
                            "val",
                            "var",
                            "class",
                            "object",
                            "interface",
                            "const",
                        )
                    ):
                        break
                    m += 1
                end = m - 1
            used[name] = used.get(name, 0) + 1
            uname = name if used[name] == 1 else f"{name}#{used[name]}"
            funcs.append((uname, i, min(end, n - 1), params))
            i = end + 1
        else:
            if t.kind == "OP" and t.text in "{(":
                i = find_close(toks, i)
            i += 1
    return funcs


def lambda_params(toks, i):
    """Если toks[i]=='{' начинает лямбду '{ a: T, b -> ...', вернуть индексы имён параметров."""
    j, names = i + 1, []
    while True:
        if toks[j].kind != "ID":
            return []
        names.append(j)
        j += 1
        if toks[j].text == ":":
            depth = 0
            while True:
                tx = toks[j].text
                if tx in ("(", "<"):
                    depth += 1
                elif tx in (")", ">") and not (tx == ">" and toks[j - 1].text == "-"):
                    depth -= 1
                if depth <= 0 and tx in (",", "->") or toks[j].line == 0:
                    break
                j += 1
        if toks[j].text == ",":
            j += 1
            continue
        return names if toks[j].text == "->" else []


# ---------------------------------------------------------------- анализ
def analyze(src):
    toks = tokenize(src)
    n = len(toks)
    toks += [SENT, SENT, SENT, SENT]
    funcs = find_functions(toks, n)

    scope_of = [GLOBAL] * n
    for name, s, e, _ in funcs:
        for k in range(s, e + 1):
            scope_of[k] = name

    # диапазоны управления и вывода
    ctrl, outr = [False] * n, [False] * n
    for i in range(n):
        t = toks[i]
        if toks[i + 1].text == "(" and t.kind in ("KW", "ID"):
            if t.text in ("if", "while", "when", "for", "repeat"):
                for k in range(i + 1, find_close(toks, i + 1) + 1):
                    ctrl[k] = True
            elif t.text in OUTPUT_FUNCS and t.kind == "ID":
                for k in range(i + 1, find_close(toks, i + 1) + 1):
                    outr[k] = True

    # объявления
    scopes, decl, order = {GLOBAL: {}}, {}, []

    def declare(idx, kind):
        sc = scope_of[idx]
        d = scopes.setdefault(sc, {})
        v = d.get(toks[idx].text)
        if v is None:
            v = Var(toks[idx].text, sc, idx, kind)
            d[v.name] = v
            order.append(v)
        decl[idx] = (v, kind)

    for name, _, _, params in funcs:
        scopes.setdefault(name, {})
        for p in params:
            declare(p, "параметр")
    for i in range(n):
        t = toks[i]
        if t.kind == "KW" and t.text in ("val", "var") and toks[i + 1].kind == "ID":
            declare(i + 1, "const" if toks[i - 1].text == "const" else t.text)
        elif (
            t.text == "for"
            and toks[i + 1].text == "("
            and toks[i + 2].kind == "ID"
            and toks[i + 3].text == "in"
        ):
            declare(i + 2, "переменная цикла")
        elif t.kind == "OP" and t.text == "{":
            for idx in lambda_params(toks, i):
                declare(idx, "параметр лямбды")

    # вхождения
    def rhs_has_input(eq_idx):
        k = eq_idx + 1
        while toks[k].line == toks[eq_idx].line and k < n:
            if (
                toks[k].kind == "ID"
                and toks[k].text in INPUT_FUNCS
                and toks[k + 1].text == "("
            ):
                return True
            k += 1
        return False

    pd = 0
    for i in range(n):
        t = toks[i]
        if t.kind == "OP":
            pd += (t.text == "(") - (t.text == ")")
            continue
        if t.kind != "ID":
            continue
        v = scopes.get(scope_of[i], {}).get(t.text) or scopes[GLOBAL].get(t.text)
        if v is None:
            continue
        prev, nxt = toks[i - 1].text if i else "", toks[i + 1].text
        if i not in decl:
            if prev in (".", "?.", "::"):
                continue
            if (
                pd > 0 and prev in ("(", ",") and nxt == "="
            ):  # именованный аргумент f(a = ...)
                continue
        v.occ += 1
        if v.lines is None:
            v.lines = []
        v.lines.append(t.line)
        if ctrl[i]:
            v.ctrl = True
        if outr[i]:
            v.out = True

        if i in decl:
            kind = decl[i][1]
            if kind in ("параметр", "параметр лямбды"):
                v.is_param = True
            elif kind in ("val", "var", "const"):
                j = i + 1
                while (
                    toks[j].line == t.line and toks[j].text not in ("=", ";") and j < n
                ):
                    j += 1
                if toks[j].text == "=" and toks[j].line == t.line:
                    if rhs_has_input(j):
                        v.from_input = True
                    else:
                        v.init_other = True
            continue

        # использование: запись или чтение
        j, chain = i + 1, False
        while True:
            if toks[j].text == "[":
                j, chain = find_close(toks, j) + 1, True
            elif (
                toks[j].text == "."
                and toks[j + 1].kind == "ID"
                and toks[j + 2].text != "("
            ):
                j, chain = j + 2, True
            else:
                break
        op = toks[j].text if toks[j].kind == "OP" else ""
        if op in ASSIGN_OPS:
            if op == "=" and not chain and rhs_has_input(j):
                v.from_input = True
            else:
                v.assign_other = True
            if chain:
                v.reads += 1  # изменение элемента/поля = обращение к объекту
        elif nxt in ("++", "--") or prev in ("++", "--"):
            v.assign_other = True
        else:
            v.reads += 1
    order.sort(key=lambda v: v.first_idx)
    return order


# ---------------------------------------------------------------- метрики
def chepin(vars_, io_only=False):
    sel = [v for v in vars_ if (v.in_io or not io_only)] if io_only else list(vars_)
    groups = {g: [v for v in sel if v.group == g] for g in "PMCT"}
    p, m, c, t = (len(groups[g]) for g in "PMCT")
    q = A1 * p + A2 * m + A3 * c + A4 * t
    return groups, (p, m, c, t), q


def num(x):
    return (str(int(x)) if float(x) == int(x) else str(x)).replace(".", ",")


def formula(counts, q):
    p, m, c, t = counts
    return (
        f"Q = {num(A1)}*{p} + {num(A2)}*{m} + {num(A3)}*{c} + {num(A4)}*{t} = {num(q)}"
    )


def build_tables(vars_):
    """Возвращает (строки табл. спенов, строки табл. Чепина, строки подробной табл.)."""
    total = sum(v.spen for v in vars_)
    spen_rows = [
        ["Идентификатор"] + [v.header for v in vars_] + ["Суммарный спен программы"],
        ["Спен"] + [str(v.spen) for v in vars_] + [str(total)],
    ]
    full, io = chepin(vars_), chepin(vars_, True)

    def names(g):
        return ", ".join(v.label for v in g) or "--"

    chep_rows = [
        ["", ("Полная метрика Чепина", 4), ("Метрика Чепина ввода/вывода", 4)],
        ["Группа переменных"] + list("PMCT") + list("PMCT"),
        ["Переменные, относящиеся к группе"]
        + [names(full[0][g]) for g in "PMCT"]
        + [names(io[0][g]) for g in "PMCT"],
        ["Количество переменных в группе"]
        + [f"{k} = {c}" for k, c in zip("pmct", full[1])]
        + [f"{k} = {c}" for k, c in zip("pmct", io[1])],
        ["Метрика Чепина", (formula(full[1], full[2]), 4), (formula(io[1], io[2]), 4)],
    ]
    detail = [
        [
            "Идентификатор",
            "Область",
            "Вид",
            "Вхождений",
            "Спен",
            "Группа",
            "Ввод/вывод",
            "Пояснение",
        ]
    ]
    for v in vars_:
        detail.append(
            [
                v.name,
                "глобальная" if v.scope == GLOBAL else v.scope,
                v.kind,
                str(v.occ),
                str(v.spen),
                v.group,
                "да" if v.in_io else "",
                v.reason(),
            ]
        )
    return spen_rows, chep_rows, detail, total, full[2], io[2]


# ---------------------------------------------------------------- вывод в консоль
def cli(path):
    vars_ = analyze(read_file(path))
    spen_rows, chep_rows, detail, total, qf, qi = build_tables(vars_)
    print("Спен программы")
    for r in spen_rows:
        print(" | ".join(c.replace("\n", " ") for c in r))
    print("\nМетрики Чепина")
    for r in chep_rows:
        print(" | ".join(c if isinstance(c, str) else c[0] for c in r))
    print("\nПодробно")
    for r in detail:
        print(" | ".join(r))


def read_file(path):
    for enc in ("utf-8-sig", "cp1251"):
        try:
            with open(path, encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            pass
    raise ValueError("Не удалось прочитать файл")


# ---------------------------------------------------------------- графический интерфейс
def gui(start_file=None):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox, scrolledtext

    class GridTable(ttk.Frame):
        def __init__(self, parent):
            super().__init__(parent)
            self.canvas = tk.Canvas(self, highlightthickness=0)
            xs = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
            ys = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
            self.canvas.configure(xscrollcommand=xs.set, yscrollcommand=ys.set)
            self.canvas.grid(row=0, column=0, sticky="nsew")
            ys.grid(row=0, column=1, sticky="ns")
            xs.grid(row=1, column=0, sticky="ew")
            self.columnconfigure(0, weight=1)
            self.rowconfigure(0, weight=1)
            self.inner = tk.Frame(self.canvas, bg="white")
            self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
            self.inner.bind(
                "<Configure>",
                lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
            )

        def show(self, rows, header_rows=1, wrap=0, left_align_from=None):
            for w in self.inner.winfo_children():
                w.destroy()
            for r, row in enumerate(rows):
                c = 0
                for cell in row:
                    text, span = (cell, 1) if isinstance(cell, str) else cell
                    head = r < header_rows or c == 0
                    tk.Label(
                        self.inner,
                        text=text,
                        relief="solid",
                        borderwidth=1,
                        bg="#e8eef7" if head else "white",
                        font=("Segoe UI", 10, "bold" if head else "normal"),
                        padx=8,
                        pady=4,
                        wraplength=wrap,
                        justify="center" if left_align_from is None else "left",
                        anchor="center" if left_align_from is None else "w",
                    ).grid(row=r, column=c, columnspan=span, sticky="nsew")
                    c += span

    class SpenTable(ttk.Frame):
        """Таблица спенов: блоки по 3 строки (подпрограмма / идентификатор / спен).
        Число идентификаторов в блоке зависит от ширины окна и пересчитывается при его изменении.
        """

        LABEL_W = 130

        def __init__(self, parent):
            super().__init__(parent)
            self.canvas = tk.Canvas(self, highlightthickness=0, bg="white")
            ys = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
            self.canvas.configure(yscrollcommand=ys.set)
            self.canvas.pack(side="left", fill="both", expand=True)
            ys.pack(side="right", fill="y")
            self.inner = tk.Frame(self.canvas, bg="white")
            self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
            self.inner.bind(
                "<Configure>",
                lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
            )
            self.canvas.bind("<Configure>", lambda e: self.render())
            self.vars, self.per_block = [], None

        def set_vars(self, vars_):
            self.vars = vars_
            self.render(force=True)

        def cell(self, r, c, text, span=1, head=False):
            tk.Label(
                self.inner,
                text=text,
                relief="solid",
                borderwidth=1,
                bg="#e8eef7" if head else "white",
                font=("Segoe UI", 10, "bold" if head else "normal"),
                padx=6,
                pady=4,
            ).grid(row=r, column=c, columnspan=span, sticky="nsew")

        def render(self, force=False):
            if not self.vars:
                return
            colw = max(70, max(len(v.name) for v in self.vars) * 9 + 20)
            avail = max(self.canvas.winfo_width(), 300)
            k = max(1, (avail - self.LABEL_W - 24) // colw)
            if k == self.per_block and not force:
                return
            self.per_block = k
            for w in self.inner.winfo_children():
                w.destroy()
            self.inner.grid_columnconfigure(0, minsize=self.LABEL_W)
            for c in range(1, k + 1):
                self.inner.grid_columnconfigure(c, minsize=colw)
            total = sum(v.spen for v in self.vars)
            for b, start in enumerate(range(0, len(self.vars), k)):
                chunk = self.vars[start : start + k]
                r = b * 4
                self.cell(r, 0, "Подпрограмма", head=True)
                c = 1
                while c <= len(chunk):  # соседние идентификаторы одной подпрограммы
                    sc, span = chunk[c - 1].scope, 1
                    while c + span <= len(chunk) and chunk[c + span - 1].scope == sc:
                        span += 1
                    self.cell(
                        r, c, "глобальная" if sc == GLOBAL else sc, span, head=True
                    )
                    c += span
                self.cell(r + 1, 0, "Идентификатор", head=True)
                self.cell(r + 2, 0, "Спен", head=True)
                for i, v in enumerate(chunk, 1):
                    self.cell(r + 1, i, v.name, head=True)
                    self.cell(r + 2, i, str(v.spen))
                tk.Frame(self.inner, height=10, bg="white").grid(row=r + 3, column=0)
            blocks = (len(self.vars) + k - 1) // k
            tk.Label(
                self.inner,
                bg="white",
                font=("Segoe UI", 11, "bold"),
                anchor="w",
                text=f"Суммарный спен программы = {total}",
            ).grid(row=blocks * 4, column=0, columnspan=k + 1, sticky="w", pady=6)

    root = tk.Tk()
    root.title("Метрики сложности потока данных (Kotlin): спен и метрика Чепина")
    root.geometry("1250x850")

    bar = ttk.Frame(root)
    bar.pack(fill="x", padx=8, pady=6)
    pw = ttk.PanedWindow(root, orient="vertical")
    pw.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    src_box = scrolledtext.ScrolledText(pw, font=("Consolas", 10), height=16, undo=True)
    pw.add(src_box, weight=1)
    nb = ttk.Notebook(pw)
    pw.add(nb, weight=2)
    t_spen, t_chep, t_det = SpenTable(nb), GridTable(nb), GridTable(nb)
    nb.add(t_spen, text="Спен")
    nb.add(t_chep, text="Метрики Чепина")
    nb.add(t_det, text="Подробно")
    status = tk.StringVar()
    ttk.Label(root, textvariable=status).pack(fill="x", padx=8, pady=(0, 6))

    def open_file(path=None):
        path = path or filedialog.askopenfilename(
            filetypes=[("Kotlin", "*.kt"), ("Все файлы", "*.*")]
        )
        if path:
            src_box.delete("1.0", "end")
            src_box.insert("1.0", read_file(path))
            status.set(f"Файл: {path}")
            run()

    def run():
        try:
            vars_ = analyze(src_box.get("1.0", "end"))
            spen_rows, chep_rows, detail, total, qf, qi = build_tables(vars_)
        except Exception as e:  # noqa
            messagebox.showerror("Ошибка анализа", str(e))
            return
        t_spen.set_vars(vars_)
        t_chep.show(chep_rows, header_rows=2, wrap=170)
        t_det.show(detail, left_align_from=0)
        status.set(
            f"Идентификаторов: {len(vars_)}.  Суммарный спен = {total}.  "
            f"Q (полная) = {num(qf)},  Q (ввод/вывод) = {num(qi)}"
        )

    ttk.Button(bar, text="Открыть файл .kt...", command=open_file).pack(side="left")
    ttk.Button(bar, text="Анализировать", command=run).pack(side="left", padx=8)

    here = os.path.dirname(os.path.abspath(__file__))
    default = start_file or os.path.join(here, "grades.kt")
    if not os.path.exists(default):
        default = os.path.join(here, "sin1.kt")
    if os.path.exists(default):
        open_file(default)
    root.mainloop()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--cli"]
    if "--cli" in sys.argv:
        cli(args[0])
    else:
        gui(args[0] if args else None)
