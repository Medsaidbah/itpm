"""Every text of the app has its French and its Arabic translation.

test_languages.py checks the texts that are in the .po files; this test finds the texts of the code and the
templates that aren't in them at all (a new text, forgotten): the app would show it in English. It reads the Python
code (gettext, gettext_lazy, ngettext, pgettext...) and the templates ({% translate %}, {% blocktranslate %} with its
plural, context and "trimmed", and _("...") in a tag), the way Django's makemessages would."""

import ast
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from scripts.compile_translations import read_po

BASE = Path(settings.BASE_DIR)
CODE_FOLDERS = ("accounts", "administration", "projects", "config")
GETTEXT = {"_", "gettext", "gettext_lazy", "ngettext", "ngettext_lazy", "pgettext", "pgettext_lazy",
           "npgettext", "npgettext_lazy", "gettext_noop"}

BLOCK = re.compile(r"{%\s*blocktranslate\b(?P<options>.*?)%}(?P<body>.*?){%\s*endblocktranslate\s*%}", re.S)
PLURAL = re.compile(r"{%\s*plural\s*%}")
SIMPLE = re.compile(r"""{%\s*translate\s+(?P<quote>["'])(?P<text>.*?)(?P=quote)(?P<options>[^%]*)%}""")
IN_A_TAG = re.compile(r"""\b_\((?P<quote>["'])(?P<text>.*?)(?P=quote)\)""")
CONTEXT = re.compile(r"""\bcontext\s+(?P<quote>["'])(?P<text>.*?)(?P=quote)""")
COMMENTS = re.compile(r"{#.*?#}|{%\s*comment\s*%}.*?{%\s*endcomment\s*%}", re.S)


def code_texts():
    """{key: where} for the Python code, keys like the .mo files store them (context\\x04text, singular\\0plural)."""
    found = {}
    for folder in CODE_FOLDERS:
        for path in sorted((BASE / folder).rglob("*.py")):
            relative = path.relative_to(BASE).as_posix()
            if "/tests/" in relative or "/migrations/" in relative or relative.endswith("tests.py"):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in GETTEXT):
                    continue
                texts = [arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]
                name = node.func.id
                if name.startswith("np"):
                    key = f"{texts[0]}\x04{texts[1]}\0{texts[2]}" if len(texts) >= 3 else None
                elif name.startswith("p"):
                    key = f"{texts[0]}\x04{texts[1]}" if len(texts) >= 2 else None
                elif name.startswith("n"):
                    key = f"{texts[0]}\0{texts[1]}" if len(texts) >= 2 else None
                else:
                    key = texts[0] if texts else None
                if key:
                    found.setdefault(key, f"{relative}:{node.lineno}")
    return found


def block_key(options, body):
    """The key of a {% blocktranslate %}: {{ name }} becomes %(name)s, and a % of the text becomes %%."""
    def one(text):
        if "trimmed" in options.split():
            text = " ".join(line.strip() for line in text.strip().splitlines())
            text = re.sub(r"\s+", " ", text)
        text = text.replace("%", "%%")
        return re.sub(r"{{\s*(\w+)\s*}}", r"%(\1)s", text)

    parts = PLURAL.split(body)
    key = one(parts[0]) if len(parts) == 1 else f"{one(parts[0])}\0{one(parts[1])}"
    context = CONTEXT.search(options)
    return f"{context.group('text')}\x04{key}" if context else key


def template_texts():
    found = {}
    for path in sorted((BASE / "templates").rglob("*")):
        if not path.is_file() or path.suffix not in (".html", ".txt"):
            continue
        relative = path.relative_to(BASE).as_posix()
        source = COMMENTS.sub("", path.read_text(encoding="utf-8"))
        for match in BLOCK.finditer(source):
            found.setdefault(block_key(match.group("options"), match.group("body")), relative)
        for match in SIMPLE.finditer(source):
            context = CONTEXT.search(match.group("options"))
            key = match.group("text")
            found.setdefault(f"{context.group('text')}\x04{key}" if context else key, relative)
        for match in IN_A_TAG.finditer(source):
            found.setdefault(match.group("text"), relative)
    return found


def missing_in(code, texts=None):
    known = set(read_po(BASE / "locale" / code / "LC_MESSAGES" / "django.po"))
    texts = texts if texts is not None else {**template_texts(), **code_texts()}
    # (a % in a {% translate %} text may be stored doubled, like Django's makemessages does)
    return sorted(f"{where}: {key!r}" for key, where in texts.items()
                  if key not in known and key.replace("%", "%%") not in known)


class EveryTextIsTranslatedTests(SimpleTestCase):
    def test_french_and_arabic_have_every_text(self):
        for code in ("fr", "ar"):
            with self.subTest(language=code):
                self.assertEqual(missing_in(code), [], f"locale/{code}: add these texts and their translation")

    def test_the_reader_finds_the_kinds_of_texts(self):
        # Not vacuous: it sees plain texts, plurals, contexts and templates
        texts = {**template_texts(), **code_texts()}
        self.assertGreater(len(texts), 500)
        self.assertIn("Board", texts)
        self.assertTrue(any("\0" in key for key in texts))
        self.assertTrue(any("\x04" in key for key in texts))
        self.assertIn("projects with a blocked task\x04Blocked", texts)

    def test_a_new_text_would_be_noticed(self):
        self.assertEqual(block_key(" trimmed ", "\n  Hello {{ name }},\n  welcome  "), "Hello %(name)s, welcome")
        self.assertEqual(block_key(" count counter=n ", "{{ counter }} day{% plural %}{{ counter }} days"),
                         "%(counter)s day\0%(counter)s days")
        self.assertEqual(block_key(" with percent=p ", "{{ percent }}% done"), "%(percent)s%% done")
        texts = {"Board": "here", "A text nobody translated yet": "templates/new.html"}
        self.assertEqual(missing_in("fr", texts), ["templates/new.html: 'A text nobody translated yet'"])
