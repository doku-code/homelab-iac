"""A terminal screen rebuilt from what a serial console received (#1236: the single-media run drives the stick's
terminal interface over the VM's serial port and keeps each screen as text, the screenshot of a serial console).

What ncurses sends for TERM=vt220 (the launcher's TERM on a serial port, launch.sh) and a little more: cursor
addressing and moves, erasing in the display and the line, characters and lines inserted and deleted, the scrolling
region, index and reverse index, the saved cursor, the line-drawing character set (shown as ASCII), the last column's
deferred wrap. Attributes and modes are read and dropped; anything else is skipped, never an error. No dependency.
"""

ACS = {"j": "+", "k": "+", "l": "+", "m": "+", "n": "+", "t": "+", "u": "+", "v": "+", "w": "+", "q": "-", "x": "|",
       "a": "#", "`": "*", "~": "o", "o": "-", "s": "_", "0": "#"}


class Screen:
    def __init__(self, rows=24, cols=80):
        self.rows, self.cols = rows, cols
        self.reset()
        self.state, self.params = "text", ""

    def reset(self):
        self.grid = [[" "] * self.cols for _ in range(self.rows)]
        self.y = self.x = 0
        self.top, self.bottom = 0, self.rows - 1
        self.saved = (0, 0)
        self.wrap = False
        self.g = ["B", "B"]
        self.shift = 0

    # What is on the screen.
    def lines(self):
        return ["".join(row).rstrip() for row in self.grid]

    def text(self):
        return "\n".join(self.lines()).rstrip("\n") + "\n"

    def __contains__(self, needle):
        return any(needle in line for line in self.lines()) or needle in " ".join(line.strip() for line in self.lines())

    # Input.
    def feed(self, data):
        if isinstance(data, bytes):
            data = data.decode("utf-8", "replace")
        for char in data:
            self.char(char)

    def char(self, c):
        state = self.state
        if state == "esc":
            self.escape(c)
        elif state == "csi":
            if c in "0123456789;":
                self.params += c
            elif c in "?>=!":  # a private sequence: read as the plain one
                pass
            elif "@" <= c <= "~":
                self.state = "text"
                self.csi(c)
            elif c == "\x1b":
                self.state = "esc"
        elif state == "charset":
            self.g[self.designate] = c
            self.state = "text"
        elif state == "osc":
            if c == "\x07":
                self.state = "text"
            elif c == "\x1b":
                self.state = "osc-esc"
        elif state == "osc-esc":
            self.state = "text" if c == "\\" else "osc"
        elif c == "\x1b":
            self.state = "esc"
        else:
            self.control(c) if c < " " or c == "\x7f" else self.put(c)

    def control(self, c):
        if c == "\r":
            self.x, self.wrap = 0, False
        elif c in "\n\x0b\x0c":
            self.index()
        elif c == "\b":
            self.x, self.wrap = max(0, self.x - 1), False
        elif c == "\t":
            self.x = min(self.cols - 1, (self.x // 8 + 1) * 8)
        elif c == "\x0e":
            self.shift = 1
        elif c == "\x0f":
            self.shift = 0

    def put(self, c):
        if self.wrap:
            self.x, self.wrap = 0, False
            self.index()
        if self.g[self.shift] == "0":
            c = ACS.get(c, c)
        self.grid[self.y][self.x] = c
        if self.x == self.cols - 1:
            self.wrap = True
        else:
            self.x += 1

    def escape(self, c):
        self.state = "text"
        if c == "[":
            self.state, self.params = "csi", ""
        elif c in "()":
            self.state, self.designate = "charset", 0 if c == "(" else 1
        elif c == "]":
            self.state = "osc"
        elif c == "7":
            self.saved = (self.y, self.x)
        elif c == "8":
            (self.y, self.x), self.wrap = self.saved, False
        elif c == "D":
            self.index()
        elif c == "E":
            self.x = 0
            self.index()
        elif c == "M":
            self.reverse_index()
        elif c == "c":
            self.reset()

    def numbers(self, default):
        values = []
        for part in self.params.split(";") if self.params else []:
            values.append(int(part) if part.isdigit() else default)
        return values

    def csi(self, final):
        # ?25l, ?7h and the like (h, l) draw nothing; ?J and ?K, the selective erase, erase as J and K.
        values = self.numbers(0)
        n = max(1, values[0]) if values else 1
        self.wrap = False
        if final in "Hf":
            row = max(1, values[0]) if values else 1
            col = max(1, values[1]) if len(values) > 1 else 1
            self.y, self.x = min(row, self.rows) - 1, min(col, self.cols) - 1
        elif final == "A":
            self.y = max(self.top if self.y >= self.top else 0, self.y - n)
        elif final == "B":
            self.y = min(self.bottom if self.y <= self.bottom else self.rows - 1, self.y + n)
        elif final == "C":
            self.x = min(self.cols - 1, self.x + n)
        elif final == "D":
            self.x = max(0, self.x - n)
        elif final == "G":
            self.x = min(n, self.cols) - 1
        elif final == "d":
            self.y = min(n, self.rows) - 1
        elif final == "J":
            self.erase_display(values[0] if values else 0)
        elif final == "K":
            self.erase_line(values[0] if values else 0)
        elif final == "X":
            for x in range(self.x, min(self.cols, self.x + n)):
                self.grid[self.y][x] = " "
        elif final == "P":
            row = self.grid[self.y]
            del row[self.x:self.x + n]
            row += [" "] * (self.cols - len(row))
        elif final == "@":
            row = self.grid[self.y]
            row[self.x:self.x] = [" "] * n
            del row[self.cols:]
        elif final in "LM" and self.top <= self.y <= self.bottom:
            for _ in range(min(n, self.bottom - self.y + 1)):
                if final == "L":
                    del self.grid[self.bottom]
                    self.grid.insert(self.y, [" "] * self.cols)
                else:
                    del self.grid[self.y]
                    self.grid.insert(self.bottom, [" "] * self.cols)
            self.x = 0
        elif final == "r":
            top = max(1, values[0]) if values else 1
            bottom = values[1] if len(values) > 1 and values[1] else self.rows
            if top < bottom <= self.rows:
                self.top, self.bottom = top - 1, bottom - 1
                self.y = self.x = 0
        elif final == "S":
            for _ in range(n):
                self.scroll_up()
        elif final == "T":
            for _ in range(n):
                self.scroll_down()

    def erase_display(self, mode):
        if mode == 2 or mode == 3:
            self.grid = [[" "] * self.cols for _ in range(self.rows)]
            return
        self.erase_line(mode)
        rows = range(self.y + 1, self.rows) if mode == 0 else range(0, self.y)
        for y in rows:
            self.grid[y] = [" "] * self.cols

    def erase_line(self, mode):
        row = self.grid[self.y]
        span = range(self.x, self.cols) if mode == 0 else range(0, self.x + 1) if mode == 1 else range(self.cols)
        for x in span:
            row[x] = " "

    def index(self):
        if self.y == self.bottom:
            self.scroll_up()
        elif self.y < self.rows - 1:
            self.y += 1

    def reverse_index(self):
        if self.y == self.top:
            self.scroll_down()
        elif self.y > 0:
            self.y -= 1

    def scroll_up(self):
        del self.grid[self.top]
        self.grid.insert(self.bottom, [" "] * self.cols)

    def scroll_down(self):
        del self.grid[self.bottom]
        self.grid.insert(self.top, [" "] * self.cols)
