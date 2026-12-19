#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cutup.py — машина нарезки текста в духе Уильяма Берроуза и Брайона Гайсина.

Методы:
  cut      классическая нарезка: текст укладывается в страницы, страница
           режется ножницами на прямоугольники, куски перемешиваются и
           склеиваются обратно (можно резать прямо по словам, как ножницами)
  fold     fold-in: страницы нескольких текстов сгибаются по вертикали и
           накладываются друг на друга — левая половина строки из одного
           текста, правая из другого
  chunk    фрагменты случайной длины из всех источников в случайном порядке
  weave    плетение: фрагменты источников по очереди, внутри каждого
           источника порядок сохраняется
  cutin    врезки: основной текст идёт по порядку, в него врезаются куски
           других текстов
  splice   сплайсинг по словам-шарнирам: чтение одного текста перескакивает
           в другой там, где у них общее слово
  markov   цепь Маркова на смеси источников с параметром «перекрёстности»
  permute  пермутации Гайсина: все перестановки слов одной фразы

Только стандартная библиотека Python 3.8+. Запустите с -h для справки,
или с -i для интерактивного режима.
"""

import argparse
import itertools
import math
import random
import re
import sys
import textwrap
from collections import defaultdict
from pathlib import Path

# ---------------------------------------------------------------- токены

TOKEN_RE = re.compile(r"\w+(?:[-'’]\w+)*|[^\w\s]")
PUNCT_RE = re.compile(r"[^\w\s'’-]|(?<!\w)[-'’]|[-'’](?!\w)")
NO_SPACE_BEFORE = set(".,!?;:…)]}»%")
NO_SPACE_AFTER = set("([{«")
SENTENCE_END = set(".!?…")

STOPWORDS = set("""
и в во не что он на я с со как а то все она так его но да ты к у же вы за
бы по только ее её мне было вот от меня еще ещё нет о из ему теперь когда
даже ну вдруг ли если уже или ни быть был него до вас нибудь опять уж вам
ведь там потом себя ничего ей может они тут где есть надо ней для мы тебя
их чем была сам чтоб без будто чего раз тоже себе под будет ж тогда кто
этот того потому этого какой совсем ним здесь этом один почти мой тем
чтобы нее сейчас были куда зачем всех никогда можно при наконец два об
другой хоть после над больше тот через эти нас про всего них какая много
разве три эту моя впрочем хорошо свою этой перед иногда лучше чуть том
нельзя такой им более всегда конечно всю между это эта
the a an and or but of to in on at by for with from is are was were be
been it its this that these those i you he she we they me him her us them
my your his our their not no so as if then than there here what which who
""".split())


def tokenize(text):
    return TOKEN_RE.findall(text)


def is_word(tok):
    return bool(tok) and (tok[0].isalnum() or tok[0] == "_")


def detok(tokens):
    """Склеивает токены обратно в текст с разумными пробелами."""
    out = []
    prev = None
    for t in tokens:
        if out and t not in NO_SPACE_BEFORE and prev not in NO_SPACE_AFTER:
            out.append(" ")
        out.append(t)
        prev = t
    return "".join(out)


def word_count(tokens):
    return sum(1 for t in tokens if is_word(t))


def fix_case(text):
    """Заглавная буква в начале каждого предложения."""
    chars = list(text)
    cap = True
    for i, ch in enumerate(chars):
        if cap and ch.isalpha():
            chars[i] = ch.upper()
            cap = False
        elif ch in SENTENCE_END:
            cap = True
    return "".join(chars)


# -------------------------------------------------------------- источники

class Source:
    def __init__(self, name, text, strip_punct=False, lower=False):
        self.name = name
        text = text.replace("\r\n", "\n")
        if strip_punct:
            text = PUNCT_RE.sub(" ", text)
        if lower:
            text = text.lower()
        self.text = text
        self.tokens = tokenize(text)

    def __repr__(self):
        return "<%s: %d слов>" % (self.name, word_count(self.tokens))


def load_sources(paths, args):
    sources = []
    for p in paths:
        if p == "-":
            sources.append(Source("stdin", sys.stdin.read(),
                                  args.no_punct, args.lower))
        else:
            path = Path(p)
            text = path.read_text(encoding=args.encoding, errors="replace")
            sources.append(Source(path.name, text, args.no_punct, args.lower))
    return [s for s in sources if s.tokens]


def fragments(tokens, rng, lo, hi):
    """Режет последовательность токенов на куски случайной длины (в словах)."""
    out = []
    i = 0
    n = len(tokens)
    while i < n:
        want = rng.randint(lo, hi)
        j = i
        words = 0
        while j < n and words < want:
            if is_word(tokens[j]):
                words += 1
            j += 1
        # прихватываем знаки препинания, прилипшие к концу куска
        while j < n and not is_word(tokens[j]) and tokens[j] in NO_SPACE_BEFORE:
            j += 1
        out.append(tokens[i:j])
        i = j
    return [f for f in out if word_count(f) > 0]


def sentence_starts(tokens):
    starts = [0]
    for i, t in enumerate(tokens[:-1]):
        if t in SENTENCE_END:
            starts.append(i + 1)
    return starts


# ------------------------------------------------------- метод: cut

def cut_points(line, n, width, snap):
    """Позиции разрезов строки на n частей; snap — сдвиг к ближайшему пробелу."""
    pts = [0]
    for k in range(1, n):
        base = round(k * width / n)
        best = base
        if snap > 0:
            for d in range(snap + 1):
                hit = None
                for cand in (base - d, base + d):
                    if 0 < cand < len(line) and line[cand] == " ":
                        hit = cand
                        break
                if hit is not None:
                    best = hit
                    break
        pts.append(max(pts[-1], min(best, len(line))))
    pts.append(max(len(line), pts[-1]))
    return pts


def make_pages(src, width, height):
    flat = " ".join(src.text.split())
    lines = textwrap.wrap(flat, width) or [""]
    pages = []
    for i in range(0, len(lines), height):
        page = lines[i:i + height]
        page += [""] * (height - len(page))
        pages.append(page)
    return pages


def cut_page(page, rows, cols, width, snap):
    """Разрезает страницу на rows×cols прямоугольников."""
    h = len(page)
    bounds = [round(r * h / rows) for r in range(rows + 1)]
    pieces = []
    for r in range(rows):
        block = page[bounds[r]:bounds[r + 1]]
        cuts = [cut_points(line, cols, width, snap) for line in block]
        for c in range(cols):
            piece = [line[pts[c]:pts[c + 1]].strip()
                     for line, pts in zip(block, cuts)]
            pieces.append(piece)
    return pieces


def glue_pieces(pieces, rows, cols):
    """Склеивает перемешанные куски обратно в страницу."""
    page = []
    for r in range(rows):
        row = pieces[r * cols:(r + 1) * cols]
        height = max(len(p) for p in row)
        widths = [max((len(s) for s in p), default=0) for p in row]
        for i in range(height):
            parts = [(p[i] if i < len(p) else "").ljust(w)
                     for p, w in zip(row, widths)]
            page.append(" ".join(parts).rstrip())
    return page


def method_cut(sources, args, rng):
    stacks = [make_pages(s, args.width, args.page) for s in sources]
    n_pages = max(len(s) for s in stacks)
    out_pages = []
    for i in range(n_pages):
        # кладём рядом i-е страницы всех источников, режем всё вместе
        layer = [st[i % len(st)] for st in stacks]
        pool = []
        for page in layer:
            pool.extend(cut_page(page, args.rows, args.cols, args.width, args.snap))
        rng.shuffle(pool)
        per = args.rows * args.cols
        for k in range(0, len(pool), per):
            out_pages.append(glue_pieces(pool[k:k + per], args.rows, args.cols))
    if args.form == "page":
        sep = "\n" + "-" * args.width + "\n"
        return [sep.join("\n".join(p) for p in out_pages)], True
    segments = []
    for p in out_pages:
        for line in p:
            line = " ".join(line.split())
            if line:
                segments.append(line)
    return limit_segments(segments, args.length), False


# ------------------------------------------------------- метод: fold

def method_fold(sources, args, rng):
    if len(sources) < 2:
        # один текст — сгибаем его сам с собой со сдвигом на полстраницы
        sources = [sources[0], sources[0]]
        offset = args.page // 2
    else:
        offset = 0
    n = len(sources)
    wrapped = []
    for idx, s in enumerate(sources):
        lines = textwrap.wrap(" ".join(s.text.split()), args.width) or [""]
        if idx and offset:
            lines = lines[offset:] + lines[:offset]
        wrapped.append(lines)
    total = max(len(w) for w in wrapped)
    out = []
    for i in range(total):
        strips = []
        for j in range(n):
            # какая полоса из какого текста: со сдвигом по строкам/страницам
            k = (j + (i // args.page if args.shift else 0)) % n
            line = wrapped[k][i % len(wrapped[k])]
            pts = cut_points(line, n, args.width, args.snap)
            strips.append(line[pts[j]:pts[j + 1]].strip())
        out.append(" ".join(x for x in strips if x))
    if args.form == "page":
        return ["\n".join(out)], True
    return limit_segments(out, args.length), False


# ------------------------------------------------- методы на фрагментах

def method_chunk(sources, args, rng):
    pool = []
    for s in sources:
        pool.extend(fragments(s.tokens, rng, args.min, args.max))
    rng.shuffle(pool)
    return limit_fragments(pool, args.length), False


def method_weave(sources, args, rng):
    streams = []
    for s in sources:
        frs = fragments(s.tokens, rng, args.min, args.max)
        start = rng.randrange(len(frs)) if args.random_start else 0
        streams.append(frs[start:] + frs[:start])
    out = []
    for group in itertools.zip_longest(*streams):
        out.extend(f for f in group if f)
    return limit_fragments(out, args.length), False


def method_cutin(sources, args, rng):
    base = fragments(sources[0].tokens, rng, args.min, args.max)
    others = []
    for s in sources[1:] or sources:
        others.extend(fragments(s.tokens, rng, args.min, args.max))
    rng.shuffle(others)
    out = []
    oi = 0
    for f in base:
        out.append(f)
        if others and rng.random() < args.rate:
            ins = others[oi % len(others)]
            oi += 1
            out.append(["["] + ins + ["]"] if args.mark else ins)
    return limit_fragments(out, args.length), False


def join_segments(segs):
    """Склеивает сегменты, не ставя пробел перед знаками препинания."""
    out = ""
    for s in segs:
        if not s:
            continue
        if out and s[0] not in NO_SPACE_BEFORE and out[-1] not in NO_SPACE_AFTER:
            out += " "
        out += s
    return out


def limit_fragments(frs, length):
    if not length:
        return [detok(f) for f in frs]
    out, words = [], 0
    for f in frs:
        if words >= length:
            break
        out.append(detok(f))
        words += word_count(f)
    return out


def limit_segments(segs, length):
    if not length:
        return segs
    out, words = [], 0
    for s in segs:
        if words >= length:
            break
        out.append(s)
        words += len(s.split())
    return out


# ------------------------------------------------------- метод: splice

def method_splice(sources, args, rng):
    index = defaultdict(list)
    for si, s in enumerate(sources):
        for pos, t in enumerate(s.tokens):
            w = t.lower()
            if is_word(t) and len(w) >= args.min_pivot and w not in STOPWORDS:
                index[w].append((si, pos))
    single = len(sources) == 1
    length = args.length or 150

    def random_start():
        si = rng.randrange(len(sources))
        return si, rng.choice(sentence_starts(sources[si].tokens))

    si, pos = random_start()
    segments, cur, words, jumps = [], [], 0, 0
    since_jump = 0
    while words < length:
        toks = sources[si].tokens
        if pos >= len(toks):
            segments.append(cur)
            cur = []
            si, pos = random_start()
            continue
        t = toks[pos]
        cur.append(t)
        pos += 1
        if not is_word(t):
            continue
        words += 1
        since_jump += 1
        w = t.lower()
        if w in index and since_jump >= args.min and rng.random() < args.rate:
            if single:
                targets = [o for o in index[w] if abs(o[1] - pos) > 20]
            else:
                targets = [o for o in index[w] if o[0] != si]
            if targets:
                si, opos = rng.choice(targets)
                pos = opos + 1
                segments.append(cur)
                cur = []
                jumps += 1
                since_jump = 0
    if cur:
        segments.append(cur)
    if args.verbose:
        print("[splice] переходов: %d" % jumps, file=sys.stderr)
    return [detok(s) for s in segments if s], False


# ------------------------------------------------------- метод: markov

def method_markov(sources, args, rng):
    k = args.order
    table = defaultdict(list)
    starts = []
    for si, s in enumerate(sources):
        toks = s.tokens
        low = [t.lower() for t in toks]
        st = set(sentence_starts(toks))
        for i in range(len(toks) - k):
            state = tuple(low[i:i + k])
            table[state].append((toks[i + k], si))
            if i in st:
                starts.append((tuple(toks[i:i + k]), si))
    if not table:
        raise SystemExit("Слишком мало текста для цепи порядка %d" % k)
    if not starts:
        starts = [(tuple(st), 0) for st in table]

    length = args.length or 150
    seq, si = rng.choice(starts)
    out = list(seq)
    segments, cur = [], list(seq)
    words = word_count(out)
    while words < length:
        state = tuple(t.lower() for t in out[-k:])
        cands = table.get(state)
        if not cands:
            segments.append(cur)
            seq, si = rng.choice(starts)
            out.extend(seq)
            cur = list(seq)
            words += word_count(seq)
            continue
        weights = [args.cross if s != si else 1.0 for _, s in cands]
        tok, nsi = rng.choices(cands, weights=weights)[0]
        if nsi != si and cur:
            segments.append(cur)
            cur = []
        si = nsi
        out.append(tok)
        cur.append(tok)
        if is_word(tok):
            words += 1
    if cur:
        segments.append(cur)
    return [detok(s) for s in segments if s], False


# ------------------------------------------------------ метод: permute

def method_permute(sources, args, rng):
    if args.phrase:
        words = args.phrase.split()
    else:
        toks = sources[0].tokens
        st = rng.choice(sentence_starts(toks))
        words = [t for t in toks[st:] if is_word(t)][: args.max]
    words = words[:10]
    n = len(words)
    total = math.factorial(n)
    want = total if args.all else min(args.count, total)
    if total <= 50000:
        perms = list(dict.fromkeys(itertools.permutations(words)))
        if not args.all:
            rng.shuffle(perms)
        perms = perms[:want]
    else:
        seen = dict()
        while len(seen) < want:
            p = words[:]
            rng.shuffle(p)
            seen[tuple(p)] = True
        perms = list(seen)
    return [" ".join(p) for p in perms], False


METHODS = {
    "cut": method_cut,
    "fold": method_fold,
    "chunk": method_chunk,
    "weave": method_weave,
    "cutin": method_cutin,
    "splice": method_splice,
    "markov": method_markov,
    "permute": method_permute,
}


# -------------------------------------------------------------- вывод

def render(segments, preformatted, args):
    if preformatted:
        text = segments[0]
        return fix_case(text) if args.fix_case else text
    if args.form == "lines" or args.method == "permute":
        lines = [fix_case(s) if args.fix_case else s for s in segments]
        return "\n".join(lines)
    if args.form == "poem":
        # строфы: случайное число строк, каждая строка — 1..2 фрагмента
        rng = random.Random(args.seed)
        lines, i = [], 0
        while i < len(segments):
            take = rng.choice((1, 1, 2))
            lines.append(join_segments(segments[i:i + take]))
            i += take
        out, i = [], 0
        while i < len(lines):
            size = rng.randint(2, 5)
            out.append("\n".join(lines[i:i + size]))
            i += size
        text = "\n\n".join(out)
        return fix_case(text) if args.fix_case else text
    text = join_segments(segments)
    if args.fix_case:
        text = fix_case(text)
    paras = []
    words = text.split()
    i = 0
    rng = random.Random(args.seed)
    while i < len(words):
        size = rng.randint(max(10, args.para // 2), max(11, args.para)) \
            if args.para else len(words)
        paras.append(textwrap.fill(" ".join(words[i:i + size]), args.width))
        i += size
    return "\n\n".join(paras)


def run(sources, args):
    if args.seed is None:
        args.seed = random.randrange(10 ** 9)
        if args.verbose or not args.interactive:
            print("[seed %d]" % args.seed, file=sys.stderr)
    rng = random.Random(args.seed)
    segs, pre = METHODS[args.method](sources, args, rng)
    return segs, pre, render(segs, pre, args)


# ---------------------------------------------------------- интерактив

HELP_REPL = """
Команды (Enter без команды — новая нарезка):
  :m МЕТОД         сменить метод (%s)
  :s ПАРАМ ЗНАЧ    установить параметр, напр. :s rate 0.4   :s seed none
  :p               показать параметры
  :load ФАЙЛ...    заменить источники   :add ФАЙЛ...  добавить источник
  :paste           вставить текст вручную (закончить строкой из одной точки)
  :src             список источников
  :k 2 5 7         сохранить строки с этими номерами в «урожай»
  :h               показать урожай       :undo  убрать последнюю строку
  :again           повторить с тем же seed
  :save ФАЙЛ       записать урожай в файл
  :q               выход
""" % ", ".join(METHODS)

PARAMS = ["method", "seed", "length", "form", "width", "page", "rows", "cols",
          "snap", "min", "max", "rate", "mark", "shift", "random_start",
          "min_pivot", "order", "cross", "phrase", "all", "count", "para",
          "fix_case", "verbose"]


def parse_value(old, raw):
    if raw.lower() in ("none", "null", "-"):
        return None
    if isinstance(old, bool):
        return raw.lower() in ("1", "true", "yes", "да", "on", "y")
    if isinstance(old, int):
        return int(raw)
    if isinstance(old, float):
        return float(raw)
    if old is None:
        for cast in (int, float):
            try:
                return cast(raw)
            except ValueError:
                pass
    return raw


def split_paths(rest):
    """Пути через пробел; пути с пробелами можно брать в кавычки."""
    return [a or b for a, b in re.findall(r'"([^"]+)"|(\S+)', rest)]


def app_dirs():
    """Папка программы (рядом с .exe) и папка с вшитыми в .exe файлами."""
    dirs = []
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).resolve().parent)
        if hasattr(sys, "_MEIPASS"):
            dirs.append(Path(sys._MEIPASS))
    else:
        dirs.append(Path(__file__).resolve().parent)
    return dirs


def default_sources(args):
    """Если тексты не указаны: .txt рядом с программой, иначе samples/."""
    for d in app_dirs():
        for folder in (d / "тексты", d, d / "samples"):
            files = sorted(str(f) for f in folder.glob("*.txt")
                           if f.name != "harvest.txt") if folder.is_dir() else []
            if files:
                return load_sources(files, args)
    return []


def interactive(sources, args):
    if not sources:
        sources = default_sources(args)
    print("=" * 60)
    print(" CUT-UP МАШИНА — нарезка текста методом Берроуза")
    print("=" * 60)
    print("Источники: %s" % (sources or "нет (загрузите :load файл или :paste)"))
    print("Enter — новая нарезка, :? — помощь, :q — выход.")
    harvest = []
    last = []
    fixed_seed = args.seed is not None
    while True:
        try:
            line = input("\n✂ %s> " % args.method).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        cmd, _, rest = line.partition(" ")
        rest = rest.strip()
        try:
            if cmd in ("", ":go", ":again"):
                if not sources:
                    print("Нет источников: :load файл или :paste")
                    continue
                if cmd != ":again" and not fixed_seed:
                    args.seed = None
                _, _, text = run(sources, args)
                last = text.split("\n")
                for i, l in enumerate(last, 1):
                    print("%3d  %s" % (i, l) if l.strip() else "")
                print("(seed %s)" % args.seed)
            elif cmd in (":?", ":help"):
                print(HELP_REPL)
            elif cmd == ":q":
                break
            elif cmd == ":m":
                if rest not in METHODS:
                    print("Нет метода. Есть: " + ", ".join(METHODS))
                else:
                    args.method = rest
            elif cmd == ":s":
                key, _, val = rest.partition(" ")
                key = key.replace("-", "_")
                if key not in PARAMS:
                    print("Неизвестный параметр. Есть: " + ", ".join(PARAMS))
                    continue
                setattr(args, key, parse_value(getattr(args, key), val.strip()))
                if key == "seed":
                    fixed_seed = args.seed is not None
            elif cmd == ":p":
                for k in PARAMS:
                    print("  %-13s %s" % (k, getattr(args, k)))
            elif cmd in (":load", ":add"):
                new = load_sources(split_paths(rest), args)
                sources = new if cmd == ":load" else sources + new
                print(sources)
            elif cmd == ":paste":
                print("Вставьте текст, в конце — строка из одной точки:")
                buf = []
                while True:
                    l = input()
                    if l.strip() == ".":
                        break
                    buf.append(l)
                sources.append(Source("вставка%d" % (len(sources) + 1),
                                      "\n".join(buf), args.no_punct, args.lower))
                print(sources)
            elif cmd == ":src":
                for s in sources:
                    print("  ", s)
            elif cmd == ":k":
                for n in rest.split():
                    i = int(n)
                    if 1 <= i <= len(last) and last[i - 1].strip():
                        harvest.append(last[i - 1].strip())
                print("В урожае %d строк" % len(harvest))
            elif cmd == ":h":
                print("\n".join(harvest) or "(пусто)")
            elif cmd == ":undo":
                if harvest:
                    harvest.pop()
            elif cmd == ":save":
                Path(rest or "harvest.txt").write_text(
                    "\n".join(harvest) + "\n", encoding="utf-8")
                print("Сохранено: %s" % (rest or "harvest.txt"))
            else:
                print("Не понял. :? — помощь")
        except (ValueError, OSError) as e:
            print("Ошибка:", e)


# ---------------------------------------------------------------- CLI

def build_parser():
    p = argparse.ArgumentParser(
        prog="cutup",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
        epilog=textwrap.dedent("""
        примеры:
          python3 cutup.py samples/*.txt
          python3 cutup.py -m fold a.txt b.txt --form page
          python3 cutup.py -m splice a.txt b.txt --rate 0.5 --form lines
          python3 cutup.py -m markov *.txt --order 2 --cross 4 -n 200
          python3 cutup.py -m permute --phrase "слово стало плотью"
          cat news.txt | python3 cutup.py -m cutin - dream.txt --mark
          python3 cutup.py -i samples/*.txt
        """))
    p.add_argument("files", nargs="*", help="тексты-источники ('-' = stdin)")
    p.add_argument("-m", "--method", choices=METHODS, default="cut")
    p.add_argument("-i", "--interactive", action="store_true",
                   help="интерактивный режим с «урожаем» удачных строк")
    p.add_argument("-s", "--seed", type=int, help="зерно случайности")
    p.add_argument("-n", "--length", type=int, default=0,
                   help="сколько слов выдать (0 = сколько получится)")
    p.add_argument("-o", "--output", help="записать результат в файл")
    p.add_argument("--form", choices=["prose", "lines", "poem", "page"],
                   default="prose", help="вид вывода (page — для cut/fold)")
    p.add_argument("--width", type=int, default=60, help="ширина строки")
    p.add_argument("--para", type=int, default=60,
                   help="примерная длина абзаца в словах (0 = без абзацев)")
    p.add_argument("--fix-case", action="store_true",
                   help="заглавные буквы в начале предложений")
    p.add_argument("--no-punct", action="store_true",
                   help="выбросить пунктуацию из источников")
    p.add_argument("--lower", action="store_true", help="всё в нижний регистр")
    p.add_argument("--encoding", default="utf-8")
    p.add_argument("-v", "--verbose", action="store_true")

    g = p.add_argument_group("cut / fold")
    g.add_argument("--page", type=int, default=12, help="строк на странице")
    g.add_argument("--rows", type=int, default=2, help="горизонтальных разрезов+1")
    g.add_argument("--cols", type=int, default=2, help="вертикальных разрезов+1")
    g.add_argument("--snap", type=int, default=0,
                   help="резать не по словам: сдвигать разрез к пробелу "
                        "на расстояние до N символов (0 = ножницы режут слова)")
    g.add_argument("--shift", action="store_true",
                   help="fold: менять тексты местами на каждой странице")

    g = p.add_argument_group("chunk / weave / cutin / splice")
    g.add_argument("--min", type=int, default=2, help="мин. длина фрагмента")
    g.add_argument("--max", type=int, default=7, help="макс. длина фрагмента")
    g.add_argument("--rate", type=float, default=0.3,
                   help="cutin: вероятность врезки; splice: вероятность прыжка")
    g.add_argument("--mark", action="store_true", help="cutin: [врезки] в скобках")
    g.add_argument("--random-start", action="store_true",
                   help="weave: каждый текст начинается со случайного места")
    g.add_argument("--min-pivot", type=int, default=4,
                   help="splice: мин. длина слова-шарнира")

    g = p.add_argument_group("markov / permute")
    g.add_argument("--order", type=int, default=2, help="markov: порядок цепи")
    g.add_argument("--cross", type=float, default=3.0,
                   help="markov: во сколько раз предпочитать переход в другой текст")
    g.add_argument("--phrase", help="permute: фраза для перестановок")
    g.add_argument("--all", action="store_true", help="permute: все перестановки")
    g.add_argument("--count", type=int, default=12, help="permute: сколько вариантов")
    return p


def setup_console():
    for stream in (sys.stdout, sys.stderr, sys.stdin):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass


def main(argv=None):
    setup_console()
    if argv is None:
        argv = sys.argv[1:]
    frozen = getattr(sys, "frozen", False)
    # двойной клик по .exe или перетаскивание файлов на него -> интерактив
    if frozen and all(not a.startswith("-") for a in argv):
        argv = ["-i"] + list(argv)
    try:
        return _main(argv)
    finally:
        if frozen and "-i" not in argv and sys.stdin.isatty():
            input("\nНажмите Enter, чтобы закрыть окно...")


def _main(argv):
    args = build_parser().parse_args(argv)
    if args.min > args.max:
        args.min, args.max = args.max, args.min
    sources = load_sources(args.files, args)
    if args.interactive:
        if args.files and "-" in args.files:
            print("stdin нельзя использовать в интерактивном режиме",
                  file=sys.stderr)
            return 2
        interactive(sources, args)
        return 0
    if not sources and not (args.method == "permute" and args.phrase):
        build_parser().print_usage(sys.stderr)
        print("нужен хотя бы один текст (файл или '-')", file=sys.stderr)
        return 2
    _, _, text = run(sources, args)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
