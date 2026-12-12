"""Tiny local web interface for the book recommender."""
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from recommender_models import HybridBookRecommender, load_catalog_from_db

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "outputs" / "book_recommender.db"

PAGE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bookmatch</title><style>
*{box-sizing:border-box}body{margin:0;background:#f7f5f0;color:#24231f;font:16px/1.5 system-ui,-apple-system,sans-serif}
main{max-width:850px;margin:64px auto;padding:0 22px}.eyebrow{color:#826a4e;text-transform:uppercase;letter-spacing:.14em;font-size:12px;font-weight:700}
h1{font:500 clamp(38px,7vw,64px)/1.05 Georgia,serif;margin:12px 0}p{color:#66645e}.panel{background:white;padding:24px;border:1px solid #e9e5dc;border-radius:16px;box-shadow:0 12px 35px #3128110c}
textarea,input{width:100%;border:1px solid #d9d4c9;border-radius:9px;padding:13px;font:inherit;background:#fff}textarea{height:120px;resize:vertical;margin:12px 0}
.row{display:flex;gap:12px;align-items:center}.row input{max-width:190px}.hint{font-size:13px;color:#777}.button{border:0;background:#344d3c;color:white;padding:13px 19px;border-radius:9px;font:600 15px system-ui;cursor:pointer}.button:disabled{opacity:.55;cursor:wait}
#status{margin:16px 0;color:#766c5d}.results{display:grid;gap:12px;margin-top:20px}.book{background:white;border:1px solid #e9e5dc;border-radius:12px;padding:18px 20px;display:grid;grid-template-columns:42px 1fr;gap:14px}.rank{font:24px Georgia;color:#b18b57}.book h2{font:20px Georgia;margin:0 0 4px}.meta{font-size:14px;color:#777}.genres{color:#826a4e;font-size:13px;margin-top:8px}
@media(max-width:560px){main{margin:36px auto}.row{align-items:stretch;flex-direction:column}.row input{max-width:none}.button{width:100%}}
</style></head><body><main><div class="eyebrow">A little help choosing your next read</div><h1>Find your next<br>favorite book.</h1><p>Describe the mood, setting, genre, or themes you’re looking for.</p>
<section class="panel"><form id="form"><label for="prompt"><strong>What do you feel like reading?</strong></label><textarea id="prompt" placeholder="A cozy fantasy with found family, low stakes, and a little magic…" required></textarea>
<div class="row"><input id="user" inputmode="numeric" placeholder="User ID (optional)" aria-label="User ID, optional"><button class="button" id="submit">Get recommendations →</button></div><div class="hint">Add a user ID to hide books you’ve already read.</div></form></section>
<div id="status" role="status"></div><section id="results" class="results"></section></main>
<script>const form=document.querySelector('#form'),btn=document.querySelector('#submit'),status=document.querySelector('#status'),results=document.querySelector('#results');
form.addEventListener('submit',async e=>{e.preventDefault();btn.disabled=true;results.innerHTML='';status.textContent='Finding a few good matches…';try{const r=await fetch('/recommend',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prompt:document.querySelector('#prompt').value,user_id:document.querySelector('#user').value})});const data=await r.json();if(!r.ok)throw Error(data.error||'Something went wrong.');status.textContent=data.length?`Here are ${data.length} books to try:`:'No close matches found. Try a different description.';results.innerHTML=data.map(b=>`<article class="book"><div class="rank">${b.rank}</div><div><h2>${esc(b.title)}</h2><div class="meta">${esc(b.authors)} · ${b.average_rating?Number(b.average_rating).toFixed(2)+' ★':'Rating unavailable'}</div><div class="genres">${esc(b.genres)}</div></div></article>`).join('')}catch(err){status.textContent=err.message}finally{btn.disabled=false}});
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}</script></body></html>'''


def create_recommender():
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Database not found: {DB_PATH}. Run python3 main.py first.")
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    catalog = load_catalog_from_db(conn)
    rec = HybridBookRecommender(catalog, conn=conn, random_state=42)
    print("Training the recommender for this session…")
    rec.train_and_evaluate()
    print("Ready. Open http://127.0.0.1:8000")
    return conn, rec


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/recommend":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(size) or b"{}")
            prompt = str(payload.get("prompt", "")).strip()
            if not prompt:
                raise ValueError("Please enter a book description.")
            raw_user = str(payload.get("user_id", "")).strip()
            user_id = int(raw_user) if raw_user else None
            if user_id is not None and not self.server.conn.execute(
                "SELECT 1 FROM users WHERE user_id = ?", (user_id,)
            ).fetchone():
                raise ValueError("That user ID was not found. Leave it blank for anonymous recommendations.")
            results = self.server.rec.recommend_top_10(prompt, user_id, self.server.conn)
            body = results.where(results.notna(), None).to_json(orient="records").encode()
            self.send_response(200)
        except (ValueError, json.JSONDecodeError) as exc:
            body = json.dumps({"error": str(exc)}).encode()
            self.send_response(400)
        except Exception as exc:
            body = json.dumps({"error": str(exc)}).encode()
            self.send_response(500)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print("[web] " + fmt % args)


if __name__ == "__main__":
    connection, recommender = create_recommender()
    server = ThreadingHTTPServer(("127.0.0.1", 8000), Handler)
    server.conn, server.rec = connection, recommender
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping the local app.")
    finally:
        server.server_close()
        connection.close()
