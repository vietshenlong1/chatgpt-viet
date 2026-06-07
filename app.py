import os
import re
import uuid
import json
import csv
import io
import sqlite3
from datetime import datetime
from difflib import SequenceMatcher
from flask import Flask, render_template, request, jsonify, Response, stream_with_context, g
from google import genai
from google.genai import types

app = Flask(__name__)
app.secret_key = os.environ.get("SESSION_SECRET", "chatgpt-viet-secret-key")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
DB_PATH = os.path.join(os.path.dirname(__file__), "database", "memory.db")
TM_DB_PATH = os.path.join(os.path.dirname(__file__), "database", "translation_memory.db")
UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), "uploads")
ALLOWED_EXTENSIONS = {"txt", "srt", "md"}
MODEL_NAME = "gemini-2.5-flash"

client = genai.Client(api_key=GEMINI_API_KEY)


# ──────────────────────────────────────────────
# Database helpers (main DB)
# ──────────────────────────────────────────────

def get_db():
    if "db" not in g:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        g.db = sqlite3.connect(DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT 'New Chat',
            mode TEXT NOT NULL DEFAULT 'normal',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT UNIQUE NOT NULL,
            value TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT NOT NULL,
            content TEXT NOT NULL,
            file_type TEXT NOT NULL,
            size INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        INSERT OR IGNORE INTO settings (key, value) VALUES ('theme', 'dark');
        INSERT OR IGNORE INTO settings (key, value) VALUES ('default_mode', 'normal');
        INSERT OR IGNORE INTO settings (key, value) VALUES ('language', 'vi');
    """)
    conn.commit()
    conn.close()


# ──────────────────────────────────────────────
# Translation Memory DB helpers
# ──────────────────────────────────────────────

def init_tm_db():
    os.makedirs(os.path.dirname(TM_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(TM_DB_PATH)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS translation_memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chinese_text TEXT NOT NULL,
            vietnamese_text TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tm_chinese ON translation_memory(chinese_text);
    """)
    conn.commit()
    conn.close()


def has_chinese(text):
    return bool(re.search(r'[\u4e00-\u9fff\u3400-\u4dbf\u20000-\u2a6df]', text))


def similarity_ratio(a, b):
    return SequenceMatcher(None, a.strip(), b.strip()).ratio()


def search_tm(text):
    """Search translation memory for a similar Chinese text.
    Returns dict with vietnamese_text, ratio, id if match >= 0.85, else None."""
    try:
        conn = sqlite3.connect(TM_DB_PATH)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, chinese_text, vietnamese_text FROM translation_memory ORDER BY created_at DESC LIMIT 1000"
        ).fetchall()
        conn.close()

        if not rows:
            return None

        best = None
        best_ratio = 0.0
        normalized = text.strip()

        for row in rows:
            ratio = similarity_ratio(normalized, row["chinese_text"])
            if ratio > best_ratio:
                best_ratio = ratio
                best = row

        if best and best_ratio >= 0.85:
            return {
                "id": best["id"],
                "vietnamese_text": best["vietnamese_text"],
                "ratio": round(best_ratio * 100)
            }
        return None
    except Exception:
        return None


def save_to_tm(chinese_text, vietnamese_text):
    """Save a translation pair; skip exact duplicates."""
    try:
        chinese_text = chinese_text.strip()
        vietnamese_text = vietnamese_text.strip()
        if not chinese_text or not vietnamese_text:
            return
        conn = sqlite3.connect(TM_DB_PATH)
        existing = conn.execute(
            "SELECT id FROM translation_memory WHERE chinese_text = ?", (chinese_text,)
        ).fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO translation_memory (chinese_text, vietnamese_text, created_at) VALUES (?, ?, ?)",
                (chinese_text, vietnamese_text, datetime.now().isoformat())
            )
            conn.commit()
        conn.close()
    except Exception:
        pass


# ──────────────────────────────────────────────
# Prompts & utilities
# ──────────────────────────────────────────────

def get_system_prompt(mode, memories=""):
    memory_block = ""
    if memories:
        memory_block = f"\n\nThông tin về người dùng (hãy nhớ để cá nhân hóa câu trả lời):\n{memories}"

    if mode == "translation":
        return f"""Bạn là chuyên gia dịch thuật tiểu thuyết Trung-Việt hàng đầu.
Nhiệm vụ: Dịch văn bản từ tiếng Trung sang tiếng Việt với chất lượng văn học cao.
Yêu cầu:
- Giữ nguyên phong cách, giọng điệu và tinh thần của bản gốc
- Dịch tự nhiên, mượt mà như được viết bằng tiếng Việt từ đầu
- Giữ nguyên tên nhân vật (phiên âm Hán-Việt hoặc âm gốc tùy ngữ cảnh)
- Bảo toàn các thành ngữ, câu tục ngữ với phiên bản Việt tương đương
- Chú thích nghĩa khi cần thiết
- Không giải thích thêm, chỉ dịch thuần túy trừ khi được yêu cầu{memory_block}"""

    if mode == "code":
        return f"""Bạn là trợ lý lập trình chuyên nghiệp, trả lời hoàn toàn bằng tiếng Việt.
Phong cách:
- Giải thích rõ ràng, dễ hiểu theo từng bước
- Cung cấp code mẫu có thể chạy được ngay
- Bình luận code bằng tiếng Việt
- Gợi ý các cách tối ưu và best practices
- Chẩn đoán lỗi chi tiết khi được hỏi về bug
- Hỗ trợ tất cả ngôn ngữ lập trình phổ biến{memory_block}"""

    return f"""Bạn là ChatGPT Việt — trợ lý AI thông minh, thân thiện, trả lời bằng tiếng Việt.
Phong cách:
- Trả lời súc tích, chính xác và hữu ích
- Dùng ngôn ngữ tự nhiên, gần gũi nhưng chuyên nghiệp
- Hỗ trợ đa dạng chủ đề: học tập, công việc, sáng tạo
- Sử dụng markdown để định dạng câu trả lời khi phù hợp{memory_block}"""


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def search_in_documents(query, documents):
    results = []
    query_lower = query.lower()
    for doc in documents:
        content = doc["content"]
        lines = content.split("\n")
        matched = []
        for i, line in enumerate(lines):
            if query_lower in line.lower():
                start = max(0, i - 1)
                end = min(len(lines), i + 2)
                context = "\n".join(lines[start:end])
                matched.append(context)
        if matched:
            results.append({
                "filename": doc["filename"],
                "matches": matched[:5],
                "total_matches": len(matched)
            })
    return results


# ──────────────────────────────────────────────
# Page routes
# ──────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/settings")
def settings_page():
    return render_template("settings.html")


@app.route("/admin")
def admin_page():
    return render_template("admin.html")


@app.route("/translation-memory")
def translation_memory_page():
    return render_template("translation_memory.html")


# ──────────────────────────────────────────────
# Session API
# ──────────────────────────────────────────────

@app.route("/api/sessions", methods=["GET"])
def list_sessions():
    db = get_db()
    sessions = db.execute(
        "SELECT * FROM sessions ORDER BY updated_at DESC"
    ).fetchall()
    return jsonify([dict(s) for s in sessions])


@app.route("/api/sessions", methods=["POST"])
def create_session():
    data = request.json or {}
    now = datetime.now().isoformat()
    session_id = str(uuid.uuid4())
    mode = data.get("mode", "normal")
    title = data.get("title", "New Chat")
    db = get_db()
    db.execute(
        "INSERT INTO sessions (id, title, mode, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (session_id, title, mode, now, now)
    )
    db.commit()
    return jsonify({"id": session_id, "title": title, "mode": mode, "created_at": now, "updated_at": now})


@app.route("/api/sessions/<session_id>", methods=["PUT"])
def update_session(session_id):
    data = request.json or {}
    db = get_db()
    now = datetime.now().isoformat()
    if "title" in data:
        db.execute("UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?", (data["title"], now, session_id))
    if "mode" in data:
        db.execute("UPDATE sessions SET mode = ?, updated_at = ? WHERE id = ?", (data["mode"], now, session_id))
    db.commit()
    session = db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return jsonify(dict(session))


@app.route("/api/sessions/<session_id>", methods=["DELETE"])
def delete_session(session_id):
    db = get_db()
    db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    db.commit()
    return jsonify({"success": True})


@app.route("/api/sessions/<session_id>/messages", methods=["GET"])
def get_messages(session_id):
    db = get_db()
    messages = db.execute(
        "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at",
        (session_id,)
    ).fetchall()
    return jsonify([dict(m) for m in messages])


# ──────────────────────────────────────────────
# Chat API (SSE streaming)
# ──────────────────────────────────────────────

@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.json or {}
    session_id = data.get("session_id")
    message = data.get("message", "").strip()
    mode = data.get("mode", "normal")

    if not session_id or not message:
        return jsonify({"error": "session_id and message are required"}), 400

    db = get_db()

    # Get conversation history (last 20 messages)
    rows = db.execute(
        "SELECT role, content FROM messages WHERE session_id = ? ORDER BY created_at DESC LIMIT 20",
        (session_id,)
    ).fetchall()
    history = [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    # Get memories
    memories = db.execute("SELECT key, value FROM memory ORDER BY updated_at DESC").fetchall()
    memory_text = "\n".join([f"- {m['key']}: {m['value']}" for m in memories]) if memories else ""

    # Get relevant documents for context
    doc_context = ""
    if len(message) > 10:
        docs = db.execute("SELECT filename, content FROM documents").fetchall()
        doc_list = [{"filename": d["filename"], "content": d["content"]} for d in docs]
        if doc_list:
            results = search_in_documents(message, doc_list)
            if results:
                doc_context = "\n\nNội dung liên quan từ tài liệu:\n"
                for r in results[:2]:
                    doc_context += f"\n[{r['filename']}]:\n" + "\n---\n".join(r["matches"][:2])

    system_prompt = get_system_prompt(mode, memory_text)

    # ── Translation Memory lookup (before Gemini) ──
    tm_hit = None
    if mode == "translation" and has_chinese(message):
        tm_hit = search_tm(message)

    # Save user message
    now = datetime.now().isoformat()
    db.execute(
        "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        (session_id, "user", message, now)
    )
    # Update session title if still default
    session = db.execute("SELECT title FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if session and session["title"] == "New Chat":
        short_title = message[:40] + ("…" if len(message) > 40 else "")
        db.execute("UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?", (short_title, now, session_id))
    else:
        db.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
    db.commit()

    user_message_with_context = message + doc_context

    def generate():
        # ── Serve from Translation Memory cache ──
        if tm_hit:
            cached_text = tm_hit["vietnamese_text"]
            yield f"data: {json.dumps({'content': cached_text}, ensure_ascii=False)}\n\n"
            # Save assistant message to history
            try:
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute(
                        "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                        (session_id, "assistant", cached_text, datetime.now().isoformat())
                    )
                    conn.commit()
            except Exception:
                pass
            yield f"data: {json.dumps({'done': True, 'cache_hit': True, 'similarity': tm_hit['ratio']})}\n\n"
            return

        # ── Call Gemini ──
        full_response = []
        try:
            contents = []
            for msg in history:
                role = "user" if msg["role"] == "user" else "model"
                contents.append(types.Content(role=role, parts=[types.Part(text=msg["content"])]))
            contents.append(types.Content(role="user", parts=[types.Part(text=user_message_with_context)]))

            stream = client.models.generate_content_stream(
                model=MODEL_NAME,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    max_output_tokens=8192,
                )
            )

            for chunk in stream:
                text = chunk.text
                if text:
                    full_response.append(text)
                    yield f"data: {json.dumps({'content': text}, ensure_ascii=False)}\n\n"

            response_text = "".join(full_response)
            if response_text:
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute(
                        "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                        (session_id, "assistant", response_text, datetime.now().isoformat())
                    )
                    conn.commit()

                # ── Auto-save to Translation Memory ──
                if mode == "translation" and has_chinese(message):
                    save_to_tm(message, response_text)

            yield f"data: {json.dumps({'done': True})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return Response(
        stream_with_context(generate()),
        content_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


# ──────────────────────────────────────────────
# Translation Memory API
# ──────────────────────────────────────────────

@app.route("/api/translation-memory", methods=["GET"])
def list_translation_memory():
    query = request.args.get("q", "").strip()
    try:
        conn = sqlite3.connect(TM_DB_PATH)
        conn.row_factory = sqlite3.Row
        if query:
            rows = conn.execute(
                "SELECT * FROM translation_memory WHERE chinese_text LIKE ? OR vietnamese_text LIKE ? ORDER BY created_at DESC",
                (f"%{query}%", f"%{query}%")
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM translation_memory ORDER BY created_at DESC"
            ).fetchall()
        conn.close()
        return jsonify([dict(r) for r in rows])
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/translation-memory/<int:tm_id>", methods=["DELETE"])
def delete_translation_memory(tm_id):
    try:
        conn = sqlite3.connect(TM_DB_PATH)
        conn.execute("DELETE FROM translation_memory WHERE id = ?", (tm_id,))
        conn.commit()
        conn.close()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/translation-memory/clear", methods=["POST"])
def clear_translation_memory():
    try:
        conn = sqlite3.connect(TM_DB_PATH)
        conn.execute("DELETE FROM translation_memory")
        conn.commit()
        conn.close()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/translation-memory/export", methods=["GET"])
def export_translation_memory():
    fmt = request.args.get("format", "csv")
    try:
        conn = sqlite3.connect(TM_DB_PATH)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, chinese_text, vietnamese_text, created_at FROM translation_memory ORDER BY created_at"
        ).fetchall()
        conn.close()

        if fmt == "json":
            data = [dict(r) for r in rows]
            return Response(
                json.dumps(data, ensure_ascii=False, indent=2),
                content_type="application/json; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="translation_memory.json"'}
            )

        # Default: CSV
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["id", "chinese_text", "vietnamese_text", "created_at"])
        for row in rows:
            writer.writerow([row["id"], row["chinese_text"], row["vietnamese_text"], row["created_at"]])

        return Response(
            "\ufeff" + output.getvalue(),  # BOM for Excel UTF-8
            content_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="translation_memory.csv"'}
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/translation-memory/import", methods=["POST"])
def import_translation_memory():
    if "file" not in request.files:
        return jsonify({"error": "Không có file nào được gửi"}), 400
    file = request.files["file"]
    if not file.filename:
        return jsonify({"error": "Chưa chọn file"}), 400

    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    content = file.read().decode("utf-8-sig", errors="ignore")  # strip BOM if present

    imported = 0
    skipped = 0
    now = datetime.now().isoformat()

    try:
        conn = sqlite3.connect(TM_DB_PATH)

        if ext == "json":
            data = json.loads(content)
            if not isinstance(data, list):
                return jsonify({"error": "JSON phải là một mảng các đối tượng"}), 400
            for item in data:
                chinese = str(item.get("chinese_text", "")).strip()
                vietnamese = str(item.get("vietnamese_text", "")).strip()
                if chinese and vietnamese:
                    existing = conn.execute(
                        "SELECT id FROM translation_memory WHERE chinese_text = ?", (chinese,)
                    ).fetchone()
                    if not existing:
                        conn.execute(
                            "INSERT INTO translation_memory (chinese_text, vietnamese_text, created_at) VALUES (?, ?, ?)",
                            (chinese, vietnamese, now)
                        )
                        imported += 1
                    else:
                        skipped += 1
        else:
            # CSV
            reader = csv.DictReader(io.StringIO(content))
            for row in reader:
                chinese = str(row.get("chinese_text", "")).strip()
                vietnamese = str(row.get("vietnamese_text", "")).strip()
                if chinese and vietnamese:
                    existing = conn.execute(
                        "SELECT id FROM translation_memory WHERE chinese_text = ?", (chinese,)
                    ).fetchone()
                    if not existing:
                        conn.execute(
                            "INSERT INTO translation_memory (chinese_text, vietnamese_text, created_at) VALUES (?, ?, ?)",
                            (chinese, vietnamese, now)
                        )
                        imported += 1
                    else:
                        skipped += 1

        conn.commit()
        conn.close()
        return jsonify({"imported": imported, "skipped": skipped})
    except json.JSONDecodeError:
        return jsonify({"error": "File JSON không hợp lệ"}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/translation-memory/stats", methods=["GET"])
def translation_memory_stats():
    try:
        conn = sqlite3.connect(TM_DB_PATH)
        total = conn.execute("SELECT COUNT(*) FROM translation_memory").fetchone()[0]
        latest = conn.execute(
            "SELECT created_at FROM translation_memory ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        conn.close()
        return jsonify({
            "total": total,
            "latest": latest[0] if latest else None
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ──────────────────────────────────────────────
# Document / File Upload API
# ──────────────────────────────────────────────

@app.route("/api/upload", methods=["POST"])
def upload_file():
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400
    file = request.files["file"]
    if not file.filename or not allowed_file(file.filename):
        return jsonify({"error": "File type not allowed. Use TXT, SRT, or MD"}), 400

    filename = file.filename
    content = file.read().decode("utf-8", errors="ignore")
    file_type = filename.rsplit(".", 1)[1].lower()
    size = len(content.encode("utf-8"))
    now = datetime.now().isoformat()

    db = get_db()
    existing = db.execute("SELECT id FROM documents WHERE filename = ?", (filename,)).fetchone()
    if existing:
        db.execute(
            "UPDATE documents SET content = ?, size = ?, created_at = ? WHERE filename = ?",
            (content, size, now, filename)
        )
        doc_id = existing["id"]
    else:
        cursor = db.execute(
            "INSERT INTO documents (filename, content, file_type, size, created_at) VALUES (?, ?, ?, ?, ?)",
            (filename, content, file_type, size, now)
        )
        doc_id = cursor.lastrowid
    db.commit()

    return jsonify({
        "id": doc_id,
        "filename": filename,
        "file_type": file_type,
        "size": size,
        "lines": content.count("\n") + 1,
        "created_at": now
    })


@app.route("/api/documents", methods=["GET"])
def list_documents():
    db = get_db()
    docs = db.execute("SELECT id, filename, file_type, size, created_at FROM documents ORDER BY created_at DESC").fetchall()
    return jsonify([dict(d) for d in docs])


@app.route("/api/documents/<int:doc_id>", methods=["DELETE"])
def delete_document(doc_id):
    db = get_db()
    db.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
    db.commit()
    return jsonify({"success": True})


@app.route("/api/search", methods=["POST"])
def search_documents():
    data = request.json or {}
    query = data.get("query", "").strip()
    if not query:
        return jsonify({"error": "query is required"}), 400

    db = get_db()
    docs = db.execute("SELECT filename, content FROM documents").fetchall()
    doc_list = [{"filename": d["filename"], "content": d["content"]} for d in docs]

    if not doc_list:
        return jsonify({"results": [], "message": "Chưa có tài liệu nào được tải lên"})

    results = search_in_documents(query, doc_list)
    return jsonify({"results": results, "query": query, "total": len(results)})


# ──────────────────────────────────────────────
# Memory API
# ──────────────────────────────────────────────

@app.route("/api/memory", methods=["GET"])
def list_memory():
    db = get_db()
    memories = db.execute("SELECT * FROM memory ORDER BY updated_at DESC").fetchall()
    return jsonify([dict(m) for m in memories])


@app.route("/api/memory", methods=["POST"])
def set_memory():
    data = request.json or {}
    key = data.get("key", "").strip()
    value = data.get("value", "").strip()
    if not key or not value:
        return jsonify({"error": "key and value are required"}), 400
    now = datetime.now().isoformat()
    db = get_db()
    db.execute(
        "INSERT INTO memory (key, value, created_at, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, now, now)
    )
    db.commit()
    mem = db.execute("SELECT * FROM memory WHERE key = ?", (key,)).fetchone()
    return jsonify(dict(mem))


@app.route("/api/memory/<int:mem_id>", methods=["DELETE"])
def delete_memory(mem_id):
    db = get_db()
    db.execute("DELETE FROM memory WHERE id = ?", (mem_id,))
    db.commit()
    return jsonify({"success": True})


@app.route("/api/memory/clear", methods=["POST"])
def clear_memory():
    db = get_db()
    db.execute("DELETE FROM memory")
    db.commit()
    return jsonify({"success": True})


# ──────────────────────────────────────────────
# Export API
# ──────────────────────────────────────────────

@app.route("/api/export/<session_id>", methods=["GET"])
def export_chat(session_id):
    fmt = request.args.get("format", "txt")
    db = get_db()
    session = db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not session:
        return jsonify({"error": "Session not found"}), 404

    messages = db.execute(
        "SELECT role, content, created_at FROM messages WHERE session_id = ? ORDER BY created_at",
        (session_id,)
    ).fetchall()

    if fmt == "json":
        data = {
            "session": dict(session),
            "messages": [dict(m) for m in messages],
            "exported_at": datetime.now().isoformat()
        }
        return Response(
            json.dumps(data, ensure_ascii=False, indent=2),
            content_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="chat-{session_id[:8]}.json"'}
        )

    lines = [f"# {session['title']}", f"Chế độ: {session['mode']}", f"Xuất lúc: {datetime.now().strftime('%Y-%m-%d %H:%M')}", ""]
    for msg in messages:
        role_label = "Bạn" if msg["role"] == "user" else "AI"
        lines.append(f"[{role_label}] {msg['created_at'][:16]}")
        lines.append(msg["content"])
        lines.append("")

    return Response(
        "\n".join(lines),
        content_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="chat-{session_id[:8]}.txt"'}
    )


# ──────────────────────────────────────────────
# Settings API
# ──────────────────────────────────────────────

@app.route("/api/settings", methods=["GET"])
def get_settings():
    db = get_db()
    rows = db.execute("SELECT key, value FROM settings").fetchall()
    return jsonify({r["key"]: r["value"] for r in rows})


@app.route("/api/settings", methods=["POST"])
def save_settings():
    data = request.json or {}
    db = get_db()
    for key, value in data.items():
        db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value))
        )
    db.commit()
    return jsonify({"success": True})


# ──────────────────────────────────────────────
# Stats API (for Admin)
# ──────────────────────────────────────────────

@app.route("/api/stats", methods=["GET"])
def get_stats():
    db = get_db()
    stats = {
        "sessions": db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
        "messages": db.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
        "memories": db.execute("SELECT COUNT(*) FROM memory").fetchone()[0],
        "documents": db.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
    }
    return jsonify(stats)


# ──────────────────────────────────────────────
# Entry point
# ──────────────────────────────────────────────

with app.app_context():
    init_db()
    init_tm_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
