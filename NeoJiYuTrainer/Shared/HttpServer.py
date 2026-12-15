"""临时 HTTP 服务的共用生命周期。

蓝屏、提权、反弹终端与文件传送都需要一个只在本机运行几秒到几分钟的 HTTP
服务：绑定随机端口、后台线程响应、关闭时释放端口。差异只在“回什么内容”，
所以这里只抽公共部分，具体响应由子类或回调实现。
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread, Timer
from time import monotonic, sleep


class _RequestHandler(BaseHTTPRequestHandler):
    """把请求转给 ``HostedHttpServer.handle``；访问日志不写标准错误。"""

    protocol_version = "HTTP/1.0"

    def do_GET(self):
        self.server.owner.handle(self)

    def log_message(self, *_args):
        """内部服务不需要访问日志，避免刷屏。"""


class HostedHttpServer:
    """监听随机端口的临时 HTTP 服务。

    Attributes:
        host: 目标回连用的本机地址；None 表示调用方只关心端口。
        path: 默认下载路径。
    """

    def __init__(self, bind_host="0.0.0.0", port=0, handler=None, ttl=None):
        """绑定端口，但不会启动响应线程。

        Args:
            bind_host: 监听地址。
            port: 端口，0 表示由系统分配。
            handler: 接收 ``BaseHTTPRequestHandler`` 的回调；省略时用
                :meth:`handle`。
            ttl: 多少秒后自动关闭；None 表示只由调用方关闭。
        """
        self.host = None
        self.path = "/"
        self._handler = handler
        self._ttl = ttl
        self._closed = False
        self._thread = None
        self._timer = None
        self._started = False
        self._httpd = ThreadingHTTPServer((bind_host, port), _RequestHandler)
        # BaseHTTPRequestHandler 通过 self.server.owner 找到真正的服务对象。
        self._httpd.owner = self
        self._httpd.daemon_threads = True

    @property
    def port(self):
        """返回实际监听的端口。"""
        return self._httpd.server_address[1]

    @property
    def closed(self):
        """服务是否已经关闭。"""
        return self._closed

    def url_for(self, host=None, path=None):
        """返回目标下载用的地址。"""
        return "http://%s:%d%s" % (
            host or self.host,
            self.port,
            path or self.path,
        )

    def start(self):
        """启动响应线程；重复调用无副作用。"""
        if self._closed:
            raise RuntimeError("HTTP 服务已关闭")
        if self._thread is not None:
            return self
        self._thread = Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.1},
            daemon=True,
        )
        self._thread.start()
        self._started = True
        if self._ttl is not None:
            timer = Timer(self._ttl, self.close)
            # 定时器也是线程，非守护的话界面退出会一直等它。
            timer.daemon = True
            timer.start()
            self._timer = timer
        return self

    def handle(self, request):
        """把请求交给构造时传入的回调；没有回调时返回 404。"""
        if self._handler is None:
            request.send_error(404)
            return
        self._handler(request)

    def close(self):
        """停止监听并等线程退出，可重复调用。"""
        if self._closed:
            return
        self._closed = True
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._started:
            self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(1)
            self._thread = None


class ScriptHttpServer(HostedHttpServer):
    """只在构造时指定的路径上回同一份脚本文本，目标取走后置位 ``served``。

    优先使用 ``NeoJiYuTrainerNet`` 的原生脚本服务；旧版 DLL 没有该导出时
    退回 Python 的 ``HostedHttpServer``。
    """

    def __init__(self, host, body, path, ttl=None):
        """初始化服务。

        Args:
            host: 目标回连用的本机地址。
            body: 脚本文本；内部按 UTF-8 编码。
            path: 写进下载地址的路径。
            ttl: 自动关闭秒数。
        """
        self.host = host
        self.path = path
        self.body = str(body).encode("utf-8")
        self.served = Event()
        self._served_ips = set()
        self._native = None
        self._port = 0
        self._closed = False
        self._started = False
        self._timer = None
        self._native_ttl = ttl
        try:
            from NeoJiYuTrainer.System.Net import Native as native

            self._native = native.script_server_start("0.0.0.0", self.body, path)
        except OSError, AttributeError:
            self._native = None
        if self._native is not None:
            self._port = self._native.port
            return
        super().__init__(ttl=ttl)
        # 基类构造会重置 host/path，回退路径要再写回自己的值。
        self.host = host
        self.path = path

    @property
    def port(self):
        """返回实际监听端口。"""
        if self._port:
            return self._port
        return super().port

    def start(self):
        """启动服务；原生路径在构造时已经开始监听。"""
        if self._started:
            return self
        if self._native is not None:
            self._started = True
            if self._native_ttl is not None:
                timer = Timer(self._native_ttl, self.close)
                timer.daemon = True
                timer.start()
                self._timer = timer
            return self
        return super().start()

    def handle(self, request):
        """返回脚本文本并记一次“已被取走”。"""
        request_path = request.path.split("?", 1)[0]
        if self.path and request_path != self.path:
            request.send_error(404)
            return
        request.send_response(200)
        request.send_header("Content-Type", "text/plain; charset=utf-8")
        request.send_header("Content-Length", str(len(self.body)))
        request.end_headers()
        request.wfile.write(self.body)
        self._served_ips.add(request.client_address[0])
        self.served.set()

    def served_count(self):
        """返回已经取走脚本的不同客户端数量。"""
        if self._native is not None:
            return self._native.served_count()
        return len(self._served_ips)

    def set_body(self, body):
        """更新脚本文本，供目标后续请求下载。"""
        data = str(body).encode("utf-8")
        self.body = data
        if self._native is not None:
            self._native.set_body(data)

    def wait(self, timeout, expected=1):
        """等至少 ``expected`` 个不同目标取走脚本。"""
        if self._native is None and expected <= 1:
            # 回退服务由 ``handle`` 置位 ``served``；基类没有 wait 方法，
            # 不能调用 ``super().wait``。
            return self.served.wait(timeout)
        deadline = monotonic() + timeout
        while not self._closed:
            if self.served_count() >= expected:
                self.served.set()
                return True
            if monotonic() >= deadline:
                return False
            sleep(0.02)
        return self.served_count() >= expected

    def close(self):
        """停止监听并释放句柄，可重复调用。"""
        if self._closed:
            return
        if self._native is not None:
            # 原生路径没有基类的 HTTP 服务对象；基类 close 会先看 _closed
            # 直接返回，所以这里自己置位并释放。
            self._closed = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            native = self._native
            self._native = None
            native.close()
            return
        # 回退路径交给基类关闭监听套接字；不能在调用前先把 _closed 置位，
        # 否则基类会直接返回，socket 不会被释放。
        super().close()
