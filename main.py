"""Chess and Checkers boti. Ishga tushirish: python main.py"""
import asyncio, html, json, logging, os, random, sqlite3, sys, time

import chess
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.types import BotCommand, CallbackQuery, Message, WebAppInfo
from aiogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb

from config import APP_URL, BOT_TOKEN, CLOCK, DB_PATH, OWNER

NAMES = {"chess": "Shaxmat", "checkers": "Shashka"}

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, banned INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS stats(uid INT, kind TEXT, rating REAL DEFAULT 1200,
 w INT DEFAULT 0, l INT DEFAULT 0, d INT DEFAULT 0, PRIMARY KEY(uid,kind));
CREATE TABLE IF NOT EXISTS games(id INTEGER PRIMARY KEY, chat INT, kind TEXT, white INT, black INT,
 moves TEXT DEFAULT '[]', status TEXT DEFAULT 'waiting', result TEXT, tw REAL, tb REAL, ts REAL, offer INT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
""")

def q(sql, *a):
    with db:
        return db.execute(sql, a)

def one(sql, *a):
    return q(sql, *a).fetchone()

CREATE_MORE = """
CREATE TABLE IF NOT EXISTS admins(id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS mutes(chat INT, uid INT, until REAL, PRIMARY KEY(chat,uid));
CREATE TABLE IF NOT EXISTS tours(id INTEGER PRIMARY KEY, chat INT, name TEXT, kind TEXT,
 status TEXT DEFAULT 'open', players TEXT DEFAULT '[]', round TEXT DEFAULT '[]', winner INT);
"""
db.executescript(CREATE_MORE)
try:
    db.execute("ALTER TABLE games ADD COLUMN tid INT")
except sqlite3.OperationalError:
    pass  # ustun allaqachon bor
STARTED = time.time()
restart = False

def setting(key, default):
    row = one("SELECT value FROM settings WHERE key=?", key)
    return row[0] if row else default

def muted(chat, uid):
    return one("SELECT 1 FROM mutes WHERE chat=? AND uid=? AND until>?", chat, uid, time.time())

def new_tour_game(t, white, black):
    clock = int(setting("clock", CLOCK))
    return q("INSERT INTO games(chat,kind,white,black,tw,tb,status,tid) VALUES(?,?,?,?,?,?,'ready',?)",
             t["chat"], t["kind"], white, black, clock, clock, t["id"]).lastrowid

def pair(t, players):
    """Olimpiya tizimi: juftliklar; toq bo'lsa oxirgisi o'yinsiz o'tadi."""
    rnd = [new_tour_game(t, *players[i:i + 2]) if i + 1 < len(players) else -players[i]
           for i in range(0, len(players), 2)]
    q("UPDATE tours SET round=? WHERE id=?", json.dumps(rnd), t["id"])

def advance(g, result):
    t = one("SELECT * FROM tours WHERE id=? AND status='running'", g["tid"])
    if not t:
        return
    rnd = json.loads(t["round"])
    if g["id"] not in rnd:
        return
    if result == "draw":  # durang: ranglar almashib qayta o'ynaladi
        rnd[rnd.index(g["id"])] = new_tour_game(t, g["black"], g["white"])
        return q("UPDATE tours SET round=? WHERE id=?", json.dumps(rnd), t["id"])
    winners = []
    for x in rnd:
        if x < 0:
            winners.append(-x)
            continue
        row = one("SELECT * FROM games WHERE id=?", x)
        if row["status"] != "done" or row["result"] == "draw":
            return
        winners.append(row[row["result"]])
    if len(winners) == 1:
        q("UPDATE tours SET status='done', winner=? WHERE id=?", winners[0], t["id"])
    else:
        pair(t, winners[::-1])  # o'yinsiz o'tgan keyingi turda o'ynaydi

# ---------- Rus shashkasi ----------
DIRS = ((-1, -1), (-1, 1), (1, -1), (1, 1))

def sq(r, c):
    return "abcdefgh"[c] + str(8 - r)

def inside(r, c):
    return 0 <= r < 8 and 0 <= c < 8

def start_board():
    return {(r, c): ("b" if r < 3 else "w") for r in range(8) for c in range(8)
            if (r + c) % 2 and (r < 3 or r > 4)}

def captures(board, pos, piece, taken):
    """Barcha to'liq urish yo'llari: (yo'l, urilganlar)."""
    result = []
    for dr, dc in DIRS:
        r, c = pos[0] + dr, pos[1] + dc
        if piece.isupper():  # damka uzoqdan uradi
            while inside(r, c) and (r, c) not in board:
                r, c = r + dr, c + dc
        victim = (r, c)
        if victim not in board or victim in taken or board[victim].lower() == piece.lower():
            continue
        r, c = r + dr, c + dc
        landings = []
        while inside(r, c) and (r, c) not in board:
            crown = piece == "w" and r == 0 or piece == "b" and r == 7
            p = piece.upper() if crown else piece
            rest = captures(board, (r, c), p, taken | {victim})
            landings.append(((r, c), rest))
            if not piece.isupper():
                break
            r, c = r + dr, c + dc
        # damka davom urish mumkin bo'lgan katakka tushishi shart
        can_go_on = any(rest for _, rest in landings)
        for land, rest in landings:
            if rest:
                result += [([land] + path, [victim] + t) for path, t in rest]
            elif not can_go_on:
                result.append(([land], [victim]))
    return result

def legal(board, side):
    mine = [(p, v) for p, v in board.items() if v.lower() == side]
    caps = []
    for pos, piece in mine:
        others = {k: v for k, v in board.items() if k != pos}
        caps += [([pos] + path, t) for path, t in captures(others, pos, piece, set())]
    if caps:  # urish majburiy
        return caps
    moves = []
    for pos, piece in mine:
        for dr, dc in DIRS:
            if piece.islower() and dr != (-1 if side == "w" else 1):
                continue
            r, c = pos[0] + dr, pos[1] + dc
            while inside(r, c) and (r, c) not in board:
                moves.append(([pos, (r, c)], []))
                if piece.islower():
                    break
                r, c = r + dr, c + dc
    return moves

def apply(board, path, taken):
    piece = board.pop(path[0])
    for v in taken:
        del board[v]
    if any(r == (0 if piece == "w" else 7) for r, _ in path[1:]):
        piece = piece.upper()
    board[path[-1]] = piece

def notation(path, taken):
    return (":" if taken else "-").join(sq(*p) for p in path)

def replay(kind, moves):
    """Yurishlardan holatni tiklaydi: (taxta, navbat 0/1, natija yoki None)."""
    if kind == "chess":
        b = chess.Board()
        for m in moves:
            b.push_uci(m)
        out = b.outcome(claim_draw=False)
        if out is None and (b.is_repetition(3) or b.is_fifty_moves()):
            return b, int(not b.turn), "draw"
        res = None if out is None else {True: "white", False: "black", None: "draw"}[out.winner]
        return b, int(not b.turn), res
    board, side, quiet = start_board(), "w", 0
    for m in moves:
        path, taken = next(x for x in legal(board, side) if notation(*x) == m)
        quiet = quiet + 1 if board[path[0]].isupper() and not taken else 0
        apply(board, path, taken)
        side = "b" if side == "w" else "w"
    res = None
    if not legal(board, side):
        res = "black" if side == "w" else "white"
    elif quiet >= 30:  # 15 yurish faqat damkalar, urishsiz
        res = "draw"
    return board, int(side == "b"), res

# ---------- O'yin ----------
selected = {}  # (game_id, user_id) -> tanlangan yo'l
router = Router()

def name(uid):
    row = one("SELECT name FROM users WHERE id=?", uid)
    return html.escape(row["name"]) if row else "—"

def stat(uid, kind):
    q("INSERT OR IGNORE INTO stats(uid,kind) VALUES(?,?)", uid, kind)
    return one("SELECT * FROM stats WHERE uid=? AND kind=?", uid, kind)

def finish(gid, result):
    """Faqat bir marta hisoblaydi (ELO, K=32)."""
    if not q("UPDATE games SET status='done', result=? WHERE id=? AND status='active'",
             result, gid).rowcount:
        return
    g = one("SELECT * FROM games WHERE id=?", gid)
    w, b = stat(g["white"], g["kind"]), stat(g["black"], g["kind"])
    score = {"white": 1, "black": 0, "draw": .5}[result]
    delta = 32 * (score - 1 / (1 + 10 ** ((b["rating"] - w["rating"]) / 400)))
    for s, pts, d in ((w, score, delta), (b, 1 - score, -delta)):
        col = {1: "w", 0: "l", .5: "d"}[pts]
        q(f"UPDATE stats SET rating=rating+?, {col}={col}+1 WHERE uid=? AND kind=?",
          d, s["uid"], g["kind"])
    if g["tid"]:
        advance(g, result)

def clocks(g):
    t = [g["tw"], g["tb"]]
    if g["status"] == "active":
        t[len(json.loads(g["moves"])) % 2] -= time.time() - g["ts"]
    return t

def check_time(gid):
    g = one("SELECT * FROM games WHERE id=?", gid)
    if g and g["status"] == "active":
        t = clocks(g)
        side = len(json.loads(g["moves"])) % 2
        if t[side] <= 0:
            finish(gid, "black" if side == 0 else "white")

def view(gid):
    g = one("SELECT * FROM games WHERE id=?", gid)
    title = f"<b>{NAMES[g['kind']]} #{gid}</b>\n⚪ {name(g['white'])}"
    if g["status"] == "waiting":
        return title + "\nRaqib kutilmoqda…", Kb(inline_keyboard=[[
            Btn(text="Qo‘shilish", callback_data=f"join:{gid}"),
            Btn(text="Bekor qilish", callback_data=f"leave:{gid}")]])
    moves = json.loads(g["moves"])
    board, turn, _ = replay(g["kind"], moves)
    t = [f"{int(max(x, 0)) // 60}:{int(max(x, 0)) % 60:02}" for x in clocks(g)]
    text = f"{title} ({t[0]})\n⚫ {name(g['black'])} ({t[1]})\n"
    if g["status"] == "done":
        res = {"white": "⚪ g‘olib", "black": "⚫ g‘olib", "draw": "Durang"}[g["result"]]
        text += f"\n🏁 {res}"
    elif g["status"] == "cancelled":
        text += "\nBekor qilindi"
    else:
        text += f"\nNavbat: {'⚪' if turn == 0 else '⚫'}"
    if moves:
        text += f"\nOxirgi yurish: {moves[-1]}"
    rows = []
    for r in range(8):
        row = []
        for c in range(8):
            if g["kind"] == "chess":
                p = board.piece_at(chess.square(c, 7 - r))
                icon = p.unicode_symbol() if p else " "
            else:
                icon = {"w": "⚪", "b": "⚫", "W": "🤍", "B": "🖤"}.get(board.get((r, c)), " ")
            row.append(Btn(text=icon, callback_data=f"mv:{gid}:{len(moves)}:{r}{c}"))
        rows.append(row)
    if g["status"] == "active":
        rows.append([Btn(text="🏳 Taslim", callback_data=f"resign:{gid}"),
                     Btn(text="🤝 Durang", callback_data=f"draw:{gid}")])
    return text, Kb(inline_keyboard=rows)

async def refresh(c, gid):
    text, kb = view(gid)
    try:
        await c.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logging.warning("edit: %s", e)

async def chess_move(c, gid, b, ply, r, col):
    key, target = (gid, c.from_user.id), chess.square(col, 7 - r)
    sel = selected.get(key)
    piece = b.piece_at(target)
    if piece and piece.color == b.turn:
        selected[key] = (ply, target)
        return await c.answer(f"Tanlandi: {chess.square_name(target)}")
    if not sel or sel[0] != ply:
        return await c.answer("Avval o‘z donangizni tanlang")
    found = [m for m in b.legal_moves if m.from_square == sel[1] and m.to_square == target]
    if not found:
        return await c.answer("Noto‘g‘ri yurish", show_alert=True)
    if len(found) > 1:  # piyoda aylanishi
        await c.message.edit_reply_markup(reply_markup=Kb(inline_keyboard=[[
            Btn(text=chess.Piece(m.promotion, b.turn).unicode_symbol(),
                callback_data=f"pr:{gid}:{ply}:{m.uci()}") for m in found]]))
        return await c.answer("Donani tanlang")
    await commit(c, gid, ply, found[0].uci())

async def checkers_move(c, gid, board, turn, ply, r, col):
    key, target = (gid, c.from_user.id), (r, col)
    options = legal(board, "wb"[turn])
    old_ply, path = selected.get(key, (ply, []))
    if old_ply != ply:
        path = []
    new = path + [target]
    if path and any(p[:len(new)] == new for p, _ in options):
        done = [x for x in options if x[0] == new]
        if done:
            return await commit(c, gid, ply, notation(*done[0]))
        selected[key] = (ply, new)
        return await c.answer("Urishni davom ettiring")
    if any(p[0] == target for p, _ in options):
        selected[key] = (ply, [target])
        return await c.answer(f"Tanlandi: {sq(r, col)}")
    await c.answer("Noto‘g‘ri yurish (urish majburiy)", show_alert=True)

async def commit(c, gid, ply, move):
    g = one("SELECT * FROM games WHERE id=?", gid)
    moves = json.loads(g["moves"])
    if g["status"] != "active" or len(moves) != ply:
        return await c.answer("Taxta eskirgan")
    t = clocks(g)
    moves.append(move)
    q("UPDATE games SET moves=?, tw=?, tb=?, ts=?, offer=NULL WHERE id=?",
      json.dumps(moves), t[0], t[1], time.time(), gid)
    selected.pop((gid, c.from_user.id), None)
    res = replay(g["kind"], moves)[2]
    if res:
        finish(gid, res)
    await c.answer()
    await refresh(c, gid)

def join_game(gid, chat, uid):
    g = one("SELECT * FROM games WHERE id=? AND chat=? AND status='waiting'", gid, chat)
    if not g or g["white"] == uid or muted(chat, uid):
        return False
    if g["white"] is None:
        q("UPDATE games SET white=? WHERE id=?", uid, gid)
    else:
        q("UPDATE games SET black=?, status='active', ts=? WHERE id=?", uid, time.time(), gid)
    return True

@router.callback_query(F.data.startswith("t:"))
async def tour_button(c: CallbackQuery):
    _, act, tid = c.data.split(":")
    t = one("SELECT * FROM tours WHERE id=? AND chat=? AND status='open'", int(tid), c.message.chat.id)
    uid = c.from_user.id
    if not t or muted(t["chat"], uid):
        return await c.answer("Mumkin emas")
    players = [p for p in json.loads(t["players"]) if p != uid]
    if act == "join":
        players.append(uid)
    q("UPDATE tours SET players=? WHERE id=?", json.dumps(players), t["id"])
    await c.answer(f"Ishtirokchilar: {len(players)}", show_alert=True)

@router.callback_query(F.data.startswith("new:"))
async def pick_kind(c: CallbackQuery):
    if c.data[4:] not in NAMES or muted(c.message.chat.id, c.from_user.id):
        return await c.answer("Siz vaqtincha cheklangansiz")
    await c.answer()
    await open_room(c.message, c.data[4:], c.from_user.id)

async def open_room(m, kind, white):
    clock = int(setting("clock", CLOCK))
    gid = q("INSERT INTO games(chat,kind,white,tw,tb) VALUES(?,?,?,?,?)",
            m.chat.id, kind, white, clock, clock).lastrowid
    text, kb = view(gid)
    await m.answer(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data)
async def buttons(c: CallbackQuery):
    action, gid, *rest = c.data.split(":")
    gid, uid = int(gid), c.from_user.id
    check_time(gid)
    g = one("SELECT * FROM games WHERE id=?", gid)
    if not g or not c.message or g["chat"] != c.message.chat.id:
        return await c.answer("O‘yin topilmadi")
    players = (g["white"], g["black"])
    if action == "join":
        if not join_game(gid, c.message.chat.id, uid):
            return await c.answer("Qo‘shilib bo‘lmaydi")
    elif uid not in players:
        return await c.answer("Siz bu o‘yinda emassiz")
    elif g["status"] in ("done", "cancelled"):
        await c.answer("O‘yin tugagan")
        return await refresh(c, gid)
    elif action == "leave":
        q("UPDATE games SET status='cancelled' WHERE id=? AND status='waiting'", gid)
    elif action == "resign":
        finish(gid, "black" if uid == g["white"] else "white")
    elif action == "draw":
        if g["offer"] is None or g["offer"] == uid:
            q("UPDATE games SET offer=? WHERE id=?", uid, gid)
            return await c.answer("Durang taklif qilindi. Raqib ham 🤝 bossa, qabul bo‘ladi",
                                  show_alert=True)
        finish(gid, "draw")
    else:
        moves = json.loads(g["moves"])
        board, turn, _ = replay(g["kind"], moves)
        if g["status"] != "active" or int(rest[0]) != len(moves):
            return await c.answer("Taxta eskirgan")
        if uid != players[turn]:
            return await c.answer("Sizning navbatingiz emas")
        ply = len(moves)
        if action == "pr":
            if g["kind"] != "chess" or chess.Move.from_uci(rest[1]) not in board.legal_moves:
                return await c.answer("Noto‘g‘ri yurish")
            return await commit(c, gid, ply, rest[1])
        r, col = int(rest[1][0]), int(rest[1][1])
        if g["kind"] == "chess":
            return await chess_move(c, gid, board, ply, r, col)
        return await checkers_move(c, gid, board, turn, ply, r, col)
    await c.answer()
    await refresh(c, gid)

# ---------- Buyruqlar ----------
HELP = """Hamma uchun: /chess /checkers /newgame /join /leave /play /profile /rating
/stats /leaderboard /history /rules
(/leave boshlangan o‘yinda taslim hisoblanadi)

Guruh adminlari: /create_room /close_room /cancel_game /kick_player /mute_player
/group_stats /group_rating /set_mode /tournament

Bot egasi: /owner /broadcast /botstats /users /ban /unban /addadmin /removeadmin
/maintenance /restart /settings"""

@router.message(Command("start", "help"))
async def help_cmd(m: Message):
    await m.answer("♟ Chess and Checkers\n\n" + HELP)

@router.message(Command("rules"))
async def rules(m: Message):
    await m.answer("Vaqt 10+0. Shaxmat: FIDE yurishlari. Rus shashkasi: urish majburiy, "
                   "oddiy dona orqaga ham uradi, damka uzoqqa yuradi.")

@router.message(Command("play"))
async def play(m: Message):
    button = (Btn(text="Mini App", web_app=WebAppInfo(url=APP_URL))
              if m.chat.type == "private" else Btn(text="Saytni ochish", url=APP_URL))
    await m.answer("O‘yin:", reply_markup=Kb(inline_keyboard=[[button]]))

@router.message(Command("chess", "checkers"))
async def new_game(m: Message, command):
    if m.chat.type == "private":
        return await m.answer("Botni guruhga qo‘shing va buyruqni o‘sha yerda yuboring.")
    if muted(m.chat.id, m.from_user.id):
        return await m.answer("Siz vaqtincha cheklangansiz")
    await open_room(m, command.command, m.from_user.id)

@router.message(Command("profile", "rating", "stats"))
async def profile(m: Message):
    lines = []
    for kind, title in NAMES.items():
        s = stat(m.from_user.id, kind)
        lines.append(f"{title}: {s['rating']:.0f} | G‘{s['w']} M{s['l']} D{s['d']}")
    await m.answer("\n".join(lines))

@router.message(Command("leaderboard"))
async def top(m: Message):
    out = []
    for kind, title in NAMES.items():
        rows = q("SELECT * FROM stats WHERE kind=? AND w+l+d>0 ORDER BY rating DESC LIMIT 10",
                 kind).fetchall()
        out.append(f"<b>{title}</b>\n" + ("\n".join(
            f"{i}. {name(s['uid'])} — {s['rating']:.0f}" for i, s in enumerate(rows, 1)) or "—"))
    await m.answer("\n\n".join(out), parse_mode="HTML")

@router.message(Command("history"))
async def history(m: Message):
    u = m.from_user.id
    rows = q("SELECT * FROM games WHERE status='done' AND (white=? OR black=?) "
             "ORDER BY id DESC LIMIT 10", u, u).fetchall()
    res = {"white": "1-0", "black": "0-1", "draw": "½-½"}
    await m.answer("\n".join(f"#{g['id']} {NAMES[g['kind']]} {res[g['result']]}" for g in rows)
                   or "Hali o‘yin yo‘q")

@router.message(Command("cancel_game"))
async def cancel(m: Message, command, bot: Bot):
    member = await bot.get_chat_member(m.chat.id, m.from_user.id)
    if not is_admin(m.from_user.id, member):
        return await m.answer("Faqat adminlar uchun")
    if not (command.args or "").isdecimal():
        return await m.answer("Misol: /cancel_game 5")
    n = q("UPDATE games SET status='cancelled' WHERE id=? AND chat=? "
          "AND status IN ('waiting','active') AND tid IS NULL", int(command.args), m.chat.id).rowcount
    await m.answer("Bekor qilindi" if n else "O‘yin topilmadi")

@router.message(Command("botstats", "ban", "unban", "broadcast", "maintenance"))
async def owner(m: Message, command, bot: Bot):
    if m.from_user.id != OWNER:
        return await m.answer("Faqat bot egasi uchun")
    cmd, arg = command.command, (command.args or "").strip()
    if cmd == "botstats":
        n = lambda s: one(s)[0]
        return await m.answer(
            f"Foydalanuvchilar: {n('SELECT COUNT(*) FROM users')}\n"
            f"O‘yinlar: {n('SELECT COUNT(*) FROM games')}\n"
            f"Faol: {n('SELECT COUNT(*) FROM games WHERE status=' + repr('active'))}")
    if cmd in ("ban", "unban") and arg.isdecimal():
        n = q("UPDATE users SET banned=? WHERE id=?", int(cmd == "ban"), int(arg)).rowcount
        return await m.answer("Bajarildi" if n else "Foydalanuvchi topilmadi")
    if cmd == "maintenance" and arg in ("on", "off"):
        q("INSERT OR REPLACE INTO settings VALUES('maintenance',?)", arg)
        return await m.answer("Texnik xizmat: " + arg)
    if cmd == "broadcast" and arg:
        sent = 0
        for row in q("SELECT id FROM users WHERE banned=0").fetchall():
            try:
                await bot.send_message(row["id"], arg)
                sent += 1
            except Exception:
                pass  # botni boshlamagan yoki bloklagan
            await asyncio.sleep(.05)
        return await m.answer(f"Yuborildi: {sent}")
    await m.answer("Format noto‘g‘ri, /help ga qarang")

def is_admin(uid, member):
    return (uid == OWNER or member.status in ("creator", "administrator")
            or bool(one("SELECT 1 FROM admins WHERE id=?", uid)))

@router.message(Command("newgame", "join", "leave"))
async def player_cmds(m: Message, command):
    chat, uid, arg = m.chat.id, m.from_user.id, (command.args or "")
    if m.chat.type == "private":
        return await m.answer("Bu buyruq guruhda ishlaydi")
    if command.command == "newgame":
        mode = setting(f"mode:{chat}", "")
        if mode and not muted(chat, uid):
            return await open_room(m, mode, uid)
        return await m.answer("Qaysi o‘yin?", reply_markup=Kb(inline_keyboard=[[
            Btn(text=t, callback_data=f"new:{k}") for k, t in NAMES.items()]]))
    gid = int(arg) if arg.isdecimal() else None
    if command.command == "join":
        row = one("SELECT id FROM games WHERE chat=? AND status='waiting' AND (? IS NULL OR id=?) "
                  "ORDER BY id DESC", chat, gid, gid)
        if not row or not join_game(row["id"], chat, uid):
            return await m.answer("Qo‘shiladigan xona yo‘q")
        gid = row["id"]
    else:
        row = one("SELECT * FROM games WHERE chat=? AND (white=? OR black=?) AND status IN "
                  "('waiting','active') AND (? IS NULL OR id=?) ORDER BY id DESC",
                  chat, uid, uid, gid, gid)
        if not row:
            return await m.answer("Siz hech qaysi o‘yinda emassiz")
        gid = row["id"]
        if row["status"] == "waiting":
            q("UPDATE games SET status='cancelled' WHERE id=?", gid)
        else:  # boshlangan o'yindan chiqish = taslim
            finish(gid, "black" if uid == row["white"] else "white")
    text, kb = view(gid)
    await m.answer(text, reply_markup=kb, parse_mode="HTML")

@router.message(Command("create_room", "close_room", "kick_player", "mute_player", "group_stats",
                        "group_rating", "set_mode", "tournament"))
async def group_admin(m: Message, command, bot: Bot):
    chat, cmd, args = m.chat.id, command.command, (command.args or "").split()
    if m.chat.type == "private":
        return await m.answer("Bu buyruq guruhda ishlaydi")
    if not is_admin(m.from_user.id, await bot.get_chat_member(chat, m.from_user.id)):
        return await m.answer("Faqat adminlar uchun")
    target = m.reply_to_message.from_user.id if m.reply_to_message else None
    if cmd == "create_room":
        kind = args[0] if args else setting(f"mode:{chat}", "chess")
        if kind in NAMES:
            return await open_room(m, kind, None)
    elif cmd == "close_room" and args and args[0].isdecimal():
        n = q("UPDATE games SET status='cancelled' WHERE id=? AND chat=? AND status='waiting'",
              int(args[0]), chat).rowcount
        return await m.answer("Xona yopildi" if n else "Ochiq xona topilmadi")
    elif cmd == "kick_player" and target:
        rows = q("SELECT * FROM games WHERE chat=? AND (white=? OR black=?) AND status IN "
                 "('waiting','ready','active')", chat, target, target).fetchall()
        for g in rows:
            if g["tid"]:  # turnirda raqibga g'alaba
                q("UPDATE games SET status='active' WHERE id=?", g["id"])
                finish(g["id"], "black" if target == g["white"] else "white")
            else:
                q("UPDATE games SET status='cancelled' WHERE id=?", g["id"])
        return await m.answer(f"Chiqarildi: {len(rows)} o‘yin")
    elif cmd == "mute_player" and target:
        mins = int(args[0]) if args and args[0].isdecimal() else 60
        q("INSERT OR REPLACE INTO mutes VALUES(?,?,?)", chat, target, time.time() + mins * 60)
        return await m.answer(f"{mins} daqiqa yangi o‘yinlardan cheklandi")
    elif cmd == "set_mode" and args and args[0] in (*NAMES, "both"):
        q("INSERT OR REPLACE INTO settings VALUES(?,?)", f"mode:{chat}",
          "" if args[0] == "both" else args[0])
        return await m.answer("Rejim: " + args[0])
    elif cmd == "group_stats":
        rows = q("SELECT status, COUNT(*) n FROM games WHERE chat=? GROUP BY status", chat).fetchall()
        labels = {"waiting": "Kutilmoqda", "ready": "Tayyor", "active": "Faol",
                  "done": "Tugagan", "cancelled": "Bekor qilingan"}
        return await m.answer("\n".join(f"{labels[r['status']]}: {r['n']}" for r in rows)
                              or "Hali o‘yin yo‘q")
    elif cmd == "group_rating":
        rows = q("SELECT CASE result WHEN 'white' THEN white ELSE black END u, COUNT(*) n FROM games "
                 "WHERE chat=? AND status='done' AND result!='draw' GROUP BY u ORDER BY n DESC LIMIT 10",
                 chat).fetchall()
        return await m.answer("\n".join(f"{i}. {name(r['u'])} — {r['n']} g‘alaba"
                              for i, r in enumerate(rows, 1)) or "Hali g‘olib yo‘q", parse_mode="HTML")
    elif cmd == "tournament":
        return await tournament(m, args)
    await m.answer("Format: /create_room chess|checkers, /close_room ID, /set_mode "
                   "chess|checkers|both. Kick va mute: o‘yinchi xabariga javob (reply) qilib yozing.")

async def tournament(m, args):
    chat, act = m.chat.id, args[0] if args else "status"
    t = one("SELECT * FROM tours WHERE chat=? ORDER BY id DESC", chat)
    live = t and t["status"] in ("open", "running")
    if act == "new" and not live and len(args) > 2 and args[1] in NAMES:
        tid = q("INSERT INTO tours(chat,kind,name) VALUES(?,?,?)",
                chat, args[1], " ".join(args[2:])).lastrowid
        return await m.answer(f"Turnir: {' '.join(args[2:])}", reply_markup=Kb(inline_keyboard=[[
            Btn(text="Qo‘shilish", callback_data=f"t:join:{tid}"),
            Btn(text="Chiqish", callback_data=f"t:leave:{tid}")]]))
    if act == "start" and live and t["status"] == "open":
        players = json.loads(t["players"])
        if len(players) < 2:
            return await m.answer("Kamida 2 o‘yinchi kerak")
        random.shuffle(players)
        q("UPDATE tours SET status='running' WHERE id=?", t["id"])
        return pair(t, players)  # taxtalarni fon vazifasi yuboradi
    if act == "cancel" and live:
        q("UPDATE tours SET status='cancelled' WHERE id=?", t["id"])
        q("UPDATE games SET status='cancelled' WHERE tid=? AND status IN ('ready','active')", t["id"])
        return await m.answer("Turnir bekor qilindi")
    if act == "status" and t:
        lines = [f"{t['name']} ({NAMES[t['kind']]})",
                 "Ishtirokchilar: " + (", ".join(map(name, json.loads(t["players"]))) or "—")]
        for x in json.loads(t["round"]):
            if x < 0:
                lines.append(f"{name(-x)}: o‘yinsiz o‘tdi")
            else:
                g = one("SELECT * FROM games WHERE id=?", x)
                lines.append(f"#{x}: {name(g['white'])} — {name(g['black'])} {g['result'] or ''}")
        if t["winner"]:
            lines.append("🏆 " + name(t["winner"]))
        return await m.answer("\n".join(lines), parse_mode="HTML")
    await m.answer("/tournament new chess|checkers NOM, /tournament start, status, cancel")

@router.message(Command("owner", "users", "addadmin", "removeadmin", "restart", "settings"))
async def owner_more(m: Message, command, dispatcher: Dispatcher):
    global restart
    if m.from_user.id != OWNER:
        return await m.answer("Faqat bot egasi uchun")
    cmd, args = command.command, (command.args or "").split()
    if cmd == "users":
        rows = q("SELECT * FROM users ORDER BY rowid DESC LIMIT 30").fetchall()
        total = one("SELECT COUNT(*) FROM users")[0]
        return await m.answer(f"Jami: {total}\n" + "\n".join(f"{r['id']} {r['name']}" for r in rows))
    if cmd in ("addadmin", "removeadmin") and args and args[0].isdecimal():
        sql = ("INSERT OR IGNORE INTO admins VALUES(?)" if cmd == "addadmin"
               else "DELETE FROM admins WHERE id=?")
        q(sql, int(args[0]))
        return await m.answer("Bajarildi")
    if cmd == "restart":
        if m.date.timestamp() < STARTED - 2:
            return  # qayta kelgan eski buyruq
        await m.answer("Qayta ishga tushyapman…")
        restart = True
        return await dispatcher.stop_polling()
    if cmd == "settings":
        if len(args) == 2 and args[0] == "clock" and args[1].isdecimal() and int(args[1]) > 0:
            q("INSERT OR REPLACE INTO settings VALUES('clock',?)", str(int(args[1]) * 60))
        return await m.answer(f"Vaqt: {int(setting('clock', CLOCK)) // 60} daqiqa\n"
                              f"Texnik xizmat: {setting('maintenance', 'off')}\n"
                              "O‘zgartirish: /settings clock 5")
    admins = ", ".join(str(r[0]) for r in q("SELECT id FROM admins")) or "—"
    await m.answer(f"Ega paneli\nBot adminlari: {admins}\n/botstats /users /broadcast /ban /unban "
                   "/addadmin /removeadmin /maintenance /settings /restart")

class Guard(BaseMiddleware):
    async def __call__(self, handler, event, data):
        u = event.from_user
        if not u:
            return
        if isinstance(event, Message) and not (event.text or "").startswith("/"):
            return
        q("INSERT INTO users(id,name) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name",
          u.id, u.full_name)
        off = one("SELECT value FROM settings WHERE key='maintenance'")
        banned = one("SELECT banned FROM users WHERE id=?", u.id)[0]
        if u.id != OWNER and (banned or off and off[0] == "on"):
            if isinstance(event, CallbackQuery):
                await event.answer("Hozircha mumkin emas")
            return
        return await handler(event, data)

async def post_ready(bot):
    for row in q("SELECT id, chat FROM games WHERE status='ready'").fetchall():
        q("UPDATE games SET status='active', ts=? WHERE id=?", time.time(), row["id"])
        text, kb = view(row["id"])
        try:
            await bot.send_message(row["chat"], text, reply_markup=kb, parse_mode="HTML")
        except Exception as e:
            q("UPDATE games SET status='ready' WHERE id=?", row["id"])
            logging.warning("post: %s", e)

async def tick(bot):
    """Tayyor turnir o'yinlarini yuboradi va vaqti tugaganlarni e'lon qiladi."""
    await post_ready(bot)
    for row in q("SELECT id, chat FROM games WHERE status='active'").fetchall():
        check_time(row["id"])
        if one("SELECT status FROM games WHERE id=?", row["id"])[0] == "done":
            text, kb = view(row["id"])
            try:
                await bot.send_message(row["chat"], "⏰ Vaqt tugadi\n" + text,
                                       reply_markup=kb, parse_mode="HTML")
            except Exception as e:
                logging.warning("timeout: %s", e)

async def watch_clocks(bot):
    while True:
        try:
            await tick(bot)
        except Exception:
            logging.exception("watch_clocks")  # bitta xato siklni to'xtatmasin
        await asyncio.sleep(5)

async def main():
    logging.basicConfig(level=logging.INFO)
    if not BOT_TOKEN or not OWNER:
        raise SystemExit(".env faylida BOT_TOKEN va OWNER_ID ni yozing")
    bot, dp = Bot(BOT_TOKEN), Dispatcher()
    router.message.middleware(Guard())
    router.callback_query.middleware(Guard())
    dp.include_router(router)
    await bot.set_my_commands([BotCommand(command=c, description=c) for c in
        ("chess", "checkers", "newgame", "join", "leave", "rating", "stats", "play", "profile", "leaderboard", "history", "rules", "help")])
    clock_task = asyncio.create_task(watch_clocks(bot))
    await bot.delete_webhook()  # Lovable webhook polling'ga xalaqit bermasin
    await dp.start_polling(bot)
    clock_task.cancel()
    if restart:
        db.close()
        os.execv(sys.executable, [sys.executable] + sys.argv)

if __name__ == "__main__":
    asyncio.run(main())
