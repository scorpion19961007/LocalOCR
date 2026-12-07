"""Real loopback Chat Completions adapter for end-to-end tests, backed by Marian."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from os import environ
import time

from app.translation.local import Marian

MODEL = None
EXPECT = "This machine works without the Internet."


class Service(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        if self.headers.get("Authorization") != "Bearer " + environ["LOCAL_OCR_TEST_KEY"]:
            self.send_error(401)
            return
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        words = payload["messages"][1]["content"]
        variant = payload["model"]
        if variant == "redirect":
            self.send_response(302)
            self.send_header("Location", "/wrong")
            self.end_headers()
            return
        if variant == "selected" and words != EXPECT:
            self.send_error(422)
            return
        if variant == "slow":
            time.sleep(1.25)
        if variant == "formula":
            parts = json.loads(words)
            if parts != ["The document is ready.", "This machine works without the Internet."]:
                self.send_error(422)
                return
            result = json.dumps([MODEL.translate(part, "en")[0] for part in parts], ensure_ascii=False)
        else:
            result, _ = MODEL.translate(words, "en")
        data = json.dumps({"choices": [{"message": {"content": result}}]}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


if __name__ == "__main__":
    MODEL = Marian()
    with ThreadingHTTPServer(("127.0.0.1", 0), Service) as server:
        print(server.server_port, flush=True)
        server.serve_forever()
