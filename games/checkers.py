"""Шашки 8×8 на двох: бити обов'язково, пішак б'є й назад, дамка ходить на будь-яку відстань.

Поле — число 0..63 (рядок*8 + стовпець, рядок 0 — верх, там чорні). Білі (0) ходять угору. Хід — повний шлях {"a": "go", "p": [звідки, …, куди]}.
"""
import random
import time

DIRS = ((-1, -1), (-1, 1), (1, -1), (1, 1))
QUIET_MAX = 30  # стільки ходів поспіль самими дамками без биття — нічия
THINK_SEC = .07  # бот думає в тому ж потоці, що й усі партії


def start_board() -> list[str]:
    """'.' — порожньо, w/b — пішаки, W/B — дамки."""
    return ["b" if r < 3 and (r + c) % 2 else "w" if r > 4 and (r + c) % 2 else "." for r in range(8) for c in range(8)]


def _king(piece: str, sq: int) -> str:
    return piece.upper() if (piece == "w" and sq < 8) or (piece == "b" and sq > 55) else piece


def captures(b: list[str], side: str) -> list[tuple[list[int], list[int]]]:
    """Усі повні биття сторони: (шлях, побиті поля). Побиті знімаємо лише наприкінці: двічі одну не б'ють."""
    foe, out = ("b" if side == "w" else "w"), []

    def go(sq, piece, path, taken):
        found = False
        r, c = divmod(sq, 8)
        for dr, dc in DIRS:
            y, x, prey = r + dr, c + dc, None
            while 0 <= y < 8 and 0 <= x < 8:
                n = y * 8 + x
                if b[n] == ".":
                    if prey is not None:
                        found = True
                        lands.append((n, prey, dr, dc))
                    elif piece.islower():
                        break
                    if prey is not None and piece.islower():
                        break
                elif prey is None and b[n].lower() == foe and n not in taken:
                    prey = n
                else:
                    break
                y, x = y + dr, x + dc
        return found

    def walk(sq, piece, path, taken):
        nonlocal lands
        lands = []
        go(sq, piece, path, taken)
        here = lands
        if not here:
            if taken:
                out.append((path, taken))
            return
        by_prey: dict[int, list] = {}
        for n, prey, *_ in here:
            by_prey.setdefault(prey, []).append(n)
        for prey, squares in by_prey.items():
            further = []
            for n in squares:  # дамка мусить стати там, звідки можна бити далі, якщо таке поле є
                lands = []
                go(n, _king(piece, n), path, taken + [prey])
                if lands:
                    further.append(n)
            for n in further or squares:
                walk(n, _king(piece, n), path + [n], taken + [prey])

    lands: list = []
    for sq, p in enumerate(b):
        if p.lower() == side:
            b[sq] = "."  # власне поле під час биття вільне
            walk(sq, p, [sq], [])
            b[sq] = p
    return out


def quiet(b: list[str], side: str) -> list[tuple[list[int], list[int]]]:
    out = []
    for sq, p in enumerate(b):
        if p.lower() != side:
            continue
        r, c = divmod(sq, 8)
        for dr, dc in DIRS:
            if p.islower() and dr != (-1 if side == "w" else 1):
                continue
            y, x = r + dr, c + dc
            while 0 <= y < 8 and 0 <= x < 8 and b[y * 8 + x] == ".":
                out.append(([sq, y * 8 + x], []))
                if p.islower():
                    break
                y, x = y + dr, x + dc
    return out


def legal(b: list[str], side: str):
    return captures(b, side) or quiet(b, side)


def apply(b: list[str], path: list[int], taken: list[int]) -> list[str]:
    b = b[:]
    p, b[path[0]] = b[path[0]], "."
    for n in taken:
        b[n] = "."
    for n in path[1:]:
        p = _king(p, n)
    b[path[-1]] = p
    return b


class Checkers:
    MIN = MAX = 2
    TURN_SEC = 60

    def __init__(self, n: int, rng: random.Random | None = None):
        if n != 2:
            raise ValueError("players")
        self.rng = rng or random.SystemRandom()
        self.board = start_board()
        self.white = self.rng.randrange(2)  # хто грає білими й починає
        self.turn = self.white
        self.over, self.winner = False, None  # winner None після кінця — нічия
        self.quiet, self.seen, self.count, self.last = 0, {}, 0, None
        self._legal = legal(self.board, "w")

    def _side(self, i: int) -> str:
        return "w" if i == self.white else "b"

    def actors(self) -> set[int]:
        return set() if self.over else {self.turn}

    def moves(self, i: int) -> list[dict]:
        return [{"a": "go", "p": p} for p, _ in self._legal] if i in self.actors() else []

    def turn_key(self):
        return self.count

    def do(self, i: int, move: dict):
        if i not in self.actors() or not isinstance(move, dict) or move.get("a") != "go":
            raise ValueError("move")
        found = next(((p, t) for p, t in self._legal if p == move.get("p")), None)
        if not found:
            raise ValueError("move")
        path, taken = found
        king = self.board[path[0]].isupper()
        self.board = apply(self.board, path, taken)
        self.count += 1
        self.last = {"n": self.count, "who": i, "p": path, "x": taken}
        self.quiet = self.quiet + 1 if king and not taken else 0
        self.turn = 1 - i
        key = "".join(self.board) + str(self.turn)
        self.seen[key] = self.seen.get(key, 0) + 1
        self._legal = legal(self.board, self._side(self.turn))
        if not self._legal:
            self.over, self.winner = True, i
        elif self.quiet >= QUIET_MAX or self.seen[key] >= 3:
            self.over = True

    def view(self, i: int) -> dict:
        return {"board": "".join(self.board), "white": self.white, "turn": self.turn, "actors": sorted(self.actors()),
                "moves": self.moves(i), "last": self.last, "over": self.over, "winner": self.winner}

    # ---------- бот ----------
    def think(self, i: int) -> dict:
        """Перебір з відсіканням, глибше — поки вистачає часу."""
        side, moves = self._side(i), self._legal[:]
        if len(moves) == 1:
            return {"a": "go", "p": moves[0][0]}
        self.rng.shuffle(moves)
        stop, best = time.perf_counter() + THINK_SEC, moves[0]
        for depth in range(1, 9):
            alpha, pick = -10**6, None
            try:
                for m in moves:
                    v = -_search(apply(self.board, *m), "b" if side == "w" else "w", depth - 1, -10**6, -alpha, stop)
                    if v > alpha:
                        alpha, pick = v, m
            except TimeoutError:
                break
            best = pick
            moves.remove(pick)
            moves.insert(0, pick)
        return {"a": "go", "p": best[0]}


def _score(b: list[str], side: str) -> int:
    s = 0
    for sq, p in enumerate(b):
        if p == "w":
            s += 100 + 4 * (7 - sq // 8) + (6 if sq > 55 else 0)
        elif p == "b":
            s -= 100 + 4 * (sq // 8) + (6 if sq < 8 else 0)
        elif p == "W":
            s += 320
        elif p == "B":
            s -= 320
    return s if side == "w" else -s


def _search(b, side, depth, alpha, beta, stop) -> int:
    if time.perf_counter() > stop:
        raise TimeoutError
    hits = captures(b, side)
    if depth <= 0 and not hits:  # посеред розміну не оцінюємо
        return _score(b, side)
    moves = hits or quiet(b, side)
    if not moves:
        return -10**5 - depth
    for m in moves:
        v = -_search(apply(b, *m), "b" if side == "w" else "w", depth - 1, -beta, -alpha, stop)
        if v >= beta:
            return v
        alpha = max(alpha, v)
    return alpha
