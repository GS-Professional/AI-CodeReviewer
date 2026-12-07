"""Exercise real loopback HTTP transport with a deterministic fixture, not an LLM."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from reviewer.diff import Change
from reviewer.baseline import review
from reviewer.model import HTTPModel

class HTTPIntegration(unittest.TestCase):
    def test_review_over_http(self):
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(body)
                finding = dict(path="a.py", line=1, category="correctness",
                               severity="medium", message="test", evidence="fixture")
                response = json.dumps({"choices":[{"message":{"content":json.dumps([finding])},
                                                  "finish_reason":"stop"}],
                                       "usage":{"prompt_tokens":11,"completion_tokens":9}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.dict("os.environ", {"NO_PROXY":"127.0.0.1", "REVIEW_API_KEY":""}):
                model = HTTPModel("http://127.0.0.1:%d/v1/chat/completions" % server.server_port,
                                  "fixture", max_output_tokens=128)
                result = review([Change("a.py", "+x", frozenset({1}), True)], model)
            self.assertTrue(result["complete"])
            self.assertEqual(len(result["findings"]), 1)
            self.assertEqual(model.stats()["completion_tokens"], 9)
            self.assertEqual(requests[0]["max_tokens"], 128)
            self.assertEqual(len(requests), 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)
