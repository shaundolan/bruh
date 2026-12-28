"""Recursive-descent parser for the Bruh agentic language.

AST nodes are tuples whose last element is always the source line,
so every runtime error can be reported with a location.
"""

from .lexer import LexError, tokenize


class ParseError(Exception):
    def __init__(self, message, line):
        super().__init__(f"line {line}: {message}")
        self.message = message
        self.line = line


COMPARISON_OPS = ("==", "!=", "<", "<=", ">", ">=")


class Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    # -- token helpers -------------------------------------------------
    def peek(self):
        return self.tokens[self.pos]

    def at(self, kind, value=None):
        k, v, _ = self.peek()
        return k == kind and (value is None or v == value)

    def next(self):
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def expect(self, kind, value=None):
        if not self.at(kind, value):
            _, v, ln = self.peek()
            want = value if value is not None else kind
            raise ParseError(f"expected {want!r}, got {v!r}", ln)
        return self.next()

    def skip_newlines(self):
        while self.at("NEWLINE"):
            self.next()

    # -- program / statements ------------------------------------------
    def parse_program(self):
        stmts = []
        self.skip_newlines()
        while not self.at("EOF"):
            stmts.append(self.parse_statement())
            self.skip_newlines()
        return ("program", stmts, 1)

    def parse_statement(self):
        kind, value, line = self.peek()
        nxt = self.tokens[self.pos + 1]
        if kind == "NAME" and nxt[0] == "OP" and nxt[1] in ("=", "["):
            # assignment statement: NAME ('[' expr ']')* '=' expr
            # (not '==', which the lexer emits separately). Plain NAME
            # targets keep the ("assign", name, expr, line) shape; indexed
            # targets produce ("assign_index", name, index_exprs, expr, line).
            self.next()
            indexes = []
            while self.at("OP", "["):
                self.next()
                indexes.append(self.parse_expression())
                self.expect("OP", "]")
            self.expect("OP", "=")
            expr = self.parse_expression()
            if not indexes:
                return ("assign", value, expr, line)
            return ("assign_index", value, indexes, expr, line)
        if kind == "KW":
            handler = {
                "let": self.parse_let,
                "fn": self.parse_fn,
                "agent": self.parse_agent,
                "goal": self.parse_goal,
                "intent": self.parse_intent,
                "capability": self.parse_capability,
                "try": self.parse_try,
                "if": self.parse_if,
                "while": self.parse_while,
                "for": self.parse_for,
                "return": self.parse_return,
                "break": self.parse_jump,
                "continue": self.parse_jump,
                "use": self.parse_use,
            }.get(value)
            if handler is not None:
                return handler()
        expr = self.parse_expression()
        return ("expr", expr, line)

    def parse_block(self):
        line = self.expect("OP", "{")[2]
        stmts = []
        self.skip_newlines()
        while not self.at("OP", "}"):
            if self.at("EOF"):
                raise ParseError("expected '}' to close block", line)
            stmts.append(self.parse_statement())
            self.skip_newlines()
        self.expect("OP", "}")
        return ("block", stmts, line)

    def parse_let(self):
        line = self.next()[2]
        name = self.expect("NAME")[1]
        self.expect("OP", "=")
        expr = self.parse_expression()
        return ("let", name, expr, line)

    def parse_fn(self):
        line = self.next()[2]
        name = self.expect("NAME")[1]
        self.expect("OP", "(")
        params = []
        if not self.at("OP", ")"):
            while True:
                params.append(self.expect("NAME")[1])
                if self.at("OP", ","):
                    self.next()
                    continue
                break
        self.expect("OP", ")")
        body = self.parse_block()
        return ("fn", name, params, body[1], line)

    def parse_agent(self):
        line = self.next()[2]
        name = self.expect("NAME")[1]
        body = self.parse_block()
        return ("agent", name, body[1], line)

    def parse_goal(self):
        line = self.next()[2]
        name = self.expect("STR")[1]
        body = self.parse_block()
        return ("goal", name, body[1], line)

    def parse_use(self):
        line = self.next()[2]
        path = self.expect("STR")[1]
        return ("use", path, line)

    def parse_intent(self):
        line = self.next()[2]
        text = self.expect("STR")[1]
        return ("intent", text, line)

    def parse_capability(self):
        line = self.next()[2]
        name = self.expect("NAME")[1]
        return ("capability", name, line)

    def parse_try(self):
        line = self.next()[2]
        body = self.parse_block()
        self.expect("KW", "fallback")
        if self.at("OP", "{"):
            fb = self.parse_block()      # fallback block: { statements... }
        else:
            fb = self.parse_expression() # fallback expression
        return ("try", body[1], fb, line)

    def parse_if(self):
        line = self.next()[2]
        cond = self.parse_expression()
        then_body = self.parse_block()
        else_body = None
        self.skip_newlines()
        if self.at("KW", "else"):
            self.next()
            if self.at("KW", "if"):
                else_body = ("block", [self.parse_if()], line)
            else:
                else_body = self.parse_block()
        return ("if", cond, then_body[1], else_body, line)

    def parse_while(self):
        line = self.next()[2]
        cond = self.parse_expression()
        body = self.parse_block()
        return ("while", cond, body[1], line)

    def parse_for(self):
        line = self.next()[2]
        name = self.expect("NAME")[1]
        self.expect("KW", "in")
        it = self.parse_expression()
        body = self.parse_block()
        return ("for", name, it, body[1], line)

    def parse_return(self):
        line = self.next()[2]
        expr = None
        if not self.at("NEWLINE") and not self.at("OP", "}") and not self.at("EOF"):
            expr = self.parse_expression()
        return ("return", expr, line)

    def parse_jump(self):
        _, value, line = self.next()
        return (value, None, line)

    # -- expressions (precedence climbing) ------------------------------
    def parse_expression(self):
        return self.parse_or()

    def parse_or(self):
        left = self.parse_and()
        while self.at("KW", "or"):
            line = self.next()[2]
            left = ("bin", "or", left, self.parse_and(), line)
        return left

    def parse_and(self):
        left = self.parse_not()
        while self.at("KW", "and"):
            line = self.next()[2]
            left = ("bin", "and", left, self.parse_not(), line)
        return left

    def parse_not(self):
        if self.at("KW", "not"):
            line = self.next()[2]
            return ("un", "not", self.parse_not(), line)
        return self.parse_compare()

    def parse_compare(self):
        left = self.parse_add()
        while self.peek()[0] == "OP" and self.peek()[1] in COMPARISON_OPS:
            tok = self.next()
            left = ("bin", tok[1], left, self.parse_add(), tok[2])
        return left

    def parse_add(self):
        left = self.parse_mul()
        while self.peek()[0] == "OP" and self.peek()[1] in ("+", "-"):
            tok = self.next()
            left = ("bin", tok[1], left, self.parse_mul(), tok[2])
        return left

    def parse_mul(self):
        left = self.parse_unary()
        while self.peek()[0] == "OP" and self.peek()[1] in ("*", "/", "%"):
            tok = self.next()
            left = ("bin", tok[1], left, self.parse_unary(), tok[2])
        return left

    def parse_unary(self):
        if self.at("OP", "-"):
            line = self.next()[2]
            return ("un", "-", self.parse_unary(), line)
        return self.parse_postfix()

    def parse_postfix(self):
        node = self.parse_atom()
        while self.at("OP", "["):
            line = self.next()[2]
            idx = self.parse_expression()
            self.expect("OP", "]")
            node = ("index", node, idx, line)
        return node

    def parse_atom(self):
        kind, value, line = self.peek()
        if kind == "NUM":
            self.next()
            return ("num", value, line)
        if kind == "STR":
            self.next()
            return ("str", value, line)
        if kind == "KW" and value in ("true", "false"):
            self.next()
            return ("bool", value == "true", line)
        if kind == "KW" and value == "null":
            self.next()
            return ("null", line)
        if kind == "NAME":
            self.next()
            if self.at("OP", "("):
                return self.parse_call(value, line)
            return ("var", value, line)
        if kind == "OP" and value == "(":
            self.next()
            expr = self.parse_expression()
            self.expect("OP", ")")
            return expr
        if kind == "OP" and value == "[":
            self.next()
            elems = []
            self.skip_newlines()
            while not self.at("OP", "]"):
                if self.at("EOF"):
                    raise ParseError("expected ']' to close list", line)
                elems.append(self.parse_expression())
                self.skip_newlines()
                if self.at("OP", ","):
                    self.next()
                    self.skip_newlines()
            self.expect("OP", "]")
            return ("list", elems, line)
        if kind == "OP" and value == "{":
            # map literal: {"key": expr, ...} — only valid in expression position
            line = self.next()[2]
            pairs = []
            self.skip_newlines()
            while not self.at("OP", "}"):
                if self.at("EOF"):
                    raise ParseError("expected '}' to close map", line)
                kk, kv, kln = self.peek()
                if kk in ("STR", "NAME"):
                    self.next()
                    key = kv
                else:
                    raise ParseError(f"map key must be a string, got {kv!r}", kln)
                self.expect("OP", ":")
                val = self.parse_expression()
                pairs.append((key, val))
                self.skip_newlines()
                if self.at("OP", ","):
                    self.next()
                    self.skip_newlines()
            self.expect("OP", "}")
            return ("map", pairs, line)
        raise ParseError(f"unexpected {value!r} in expression", line)

    def parse_call(self, name, line):
        self.expect("OP", "(")
        args = []
        self.skip_newlines()
        while not self.at("OP", ")"):
            if self.at("EOF"):
                raise ParseError(f"expected ')' to close call to {name}", line)
            args.append(self.parse_expression())
            self.skip_newlines()
            if self.at("OP", ","):
                self.next()
                self.skip_newlines()
        self.expect("OP", ")")
        return ("call", name, args, line)


def parse(source):
    """Lex + parse Bruh source into a ('program', stmts, line) AST."""
    try:
        tokens = tokenize(source)
    except LexError as exc:
        raise ParseError(exc.message, exc.line) from exc
    return Parser(tokens).parse_program()