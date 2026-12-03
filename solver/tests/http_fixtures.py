"""ソケットを開かずにHTTPハンドラーのリクエストと応答を検査する。"""
from http.client import HTTPResponse
from io import BytesIO
from types import SimpleNamespace


class MemorySocket:
    def __init__(self, incoming):
        self.incoming = incoming
        self.outgoing = BytesIO()

    def makefile(self, mode, *args):
        return BytesIO(self.incoming)

    def sendall(self, data):
        self.outgoing.write(data)


def request(handler, path='/', body=None, headers=None):
    port = 8766
    fields = {'Host': f'127.0.0.1:{port}'}
    method, payload = 'GET', b''
    if body is not None:
        method, payload = 'POST', body.encode('utf-8')
        fields['Content-Length'] = str(len(payload))
    fields.update(headers or {})
    head = '\r\n'.join([f'{method} {path} HTTP/1.1', *(f'{key}: {value}' for key, value in fields.items()), '', ''])
    connection = MemorySocket(head.encode('latin-1') + payload)
    handler(connection, ('127.0.0.1', port), SimpleNamespace(server_port=port))
    with HTTPResponse(MemorySocket(connection.outgoing.getvalue())) as response:
        response.begin()
        return response.status, response.read()
