"""Lexical analysis for the Bruh agentic language."""

KEYWORDS = {
    "let", "if", "else", "while", "for", "in", "return", "true", "false",
    "null", "fn", "try", "fallback", "goal", "intent", "capability",
    "agent", "and", "or", "not", "break", "continue", "use",
}

TWO_CHAR_OPS = {"==", "!=", "<=", ">="}
ONE_CHAR_OPS = set("+-*/%(){}[],:=<>")


class LexError(Exception):
    def __init__(self, message, line):
        super().__init__(f"line {line}: {message}")
        self.message = message
        self.line = line


class Lexer:
    """Turns Bruh source text into a stream of (kind, value, line) tokens."""

    def __init__(self, source):
        self.src = source
        self.pos = 0
        self.line = 1
        self.tokens = []

    def tokenize(self):
        while self.pos < len(self.src):
            ch = self.src[self.pos]
            if ch == "\n":
                self.line += 1
                self.pos += 1
                if not self.tokens or self.tokens[-1][0] == "NEWLINE":
                    continue
                self.tokens.append(("NEWLINE", "\n", self.line))
                continue
            if ch in " \t\r":
                self.pos += 1
                continue
            if ch == ";":
                # semicolon is an alternative statement separator (like a newline)
                self.pos += 1
                if not self.tokens or self.tokens[-1][0] == "NEWLINE":
                    continue
                self.tokens.append(("NEWLINE", "\n", self.line))
                continue
            if ch == "#":
                while self.pos < len(self.src) and self.src[self.pos] != "\n":
                    self.pos += 1
                continue
            if ch == '"':
                self.tokens.append(self._string())
                continue
            if ch.isdigit():
                self.tokens.append(self._number())
                continue
            if ch.isalpha() or ch == "_":
                self.tokens.append(self._name())
                continue
            two = self.src[self.pos:self.pos + 2]
            if two in TWO_CHAR_OPS:
                self.tokens.append(("OP", two, self.line))
                self.pos += 2
                continue
            if ch in ONE_CHAR_OPS:
                self.tokens.append(("OP", ch, self.line))
                self.pos += 1
                continue
            raise LexError(f"unexpected character {ch!r}", self.line)
        self.tokens.append(("EOF", None, self.line))
        return self.tokens

    def _string(self):
        start_line = self.line
        self.pos += 1  # opening quote
        buf = []
        while True:
            if self.pos >= len(self.src) or self.src[self.pos] == "\n":
                raise LexError("unterminated string", start_line)
            ch = self.src[self.pos]
            if ch == "\\":
                self.pos += 1
                if self.pos >= len(self.src):
                    raise LexError("unterminated escape sequence", start_line)
                esc = self.src[self.pos]
                buf.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(esc, "\\" + esc))
                self.pos += 1
                continue
            if ch == '"':
                self.pos += 1
                break
            buf.append(ch)
            self.pos += 1
        return ("STR", "".join(buf), start_line)

    def _number(self):
        start = self.pos
        while self.pos < len(self.src) and (self.src[self.pos].isdigit() or self.src[self.pos] == "."):
            self.pos += 1
        text = self.src[start:self.pos]
        if text.count(".") > 1:
            raise LexError(f"invalid number {text!r}", self.line)
        value = float(text) if "." in text else int(text)
        return ("NUM", value, self.line)

    def _name(self):
        start = self.pos
        while self.pos < len(self.src) and (self.src[self.pos].isalnum() or self.src[self.pos] == "_"):
            self.pos += 1
        text = self.src[start:self.pos]
        kind = "KW" if text in KEYWORDS else "NAME"
        return (kind, text, self.line)


def tokenize(source):
    return Lexer(source).tokenize()