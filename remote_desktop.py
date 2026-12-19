
#!/usr/bin/env python3
"""手机远程控制电脑 - 服务端
手机浏览器打开 http://电脑IP:5000 即可观看并操作电脑桌面
依赖: pip install flask flask-socketio mss pyautogui pyperclip pillow
"""

import io, os, sys, time, struct, random, socket, threading, logging
from PIL import Image
import pyautogui
import pyperclip

logging.basicConfig(level=logging.WARNING)
log = logging.getLogger("remote")

import mss
import mss.tools

from flask import Flask, request, render_template_string, session
from flask_socketio import SocketIO, emit

# ============ 配置 ============
PORT = 5000
JPEG_QUALITY = 40        # JPEG 质量 (1-100)，越低越快
FPS_TARGET = 3           # 目标帧率
TOKEN = "".join(random.choices("0123456789", k=6))  # 6位验证码

app = Flask(__name__)
app.config["SECRET_KEY"] = os.urandom(24).hex()
socketio = SocketIO(app, async_mode="threading", cors_allowed_origins="*")

# ============ 截图引擎 ============
class ScreenCapture:
    def __init__(self):
        self.sct = mss.mss()
        self.monitor = self.sct.monitors[1]  # 主显示器
        self.running = False
        self.thread = None
        self.clients = 0
        self.lock = threading.Lock()
        self._last_frame = None
        self._last_time = 0

    @property
    def width(self): return self.monitor["width"]
    @property
    def height(self): return self.monitor["height"]

    def start(self):
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False

    def _loop(self):
        interval = 1.0 / FPS_TARGET
        while self.running:
            t0 = time.time()
            try:
                # 截图
                img = self.sct.grab(self.monitor)
                pil_img = Image.frombytes("RGB", img.size, img.bgra, "raw", "BGRX")
                # 压缩为 JPEG
                buf = io.BytesIO()
                pil_img.save(buf, format="JPEG", quality=JPEG_QUALITY)
                jpg = buf.getvalue()
                # 推送
                with self.lock:
                    if self.clients > 0:
                        socketio.emit("frame", jpg, namespace="/ctrl")
            except Exception as e:
                log.warning(f"capture: {e}")
            # 帧率控制
            elapsed = time.time() - t0
            if elapsed < interval:
                time.sleep(interval - elapsed)

    def add_client(self):
        with self.lock:
            self.clients += 1
            if self.clients == 1:
                self.start()

    def remove_client(self):
        with self.lock:
            self.clients = max(0, self.clients - 1)
            if self.clients == 0:
                self.stop()

capture = ScreenCapture()

# ============ 控制处理 ============
pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0

def do_mouse_move(x, y):
    """移动鼠标"""
    pyautogui.moveTo(x, y, duration=0)

def do_mouse_click(x, y, button="left"):
    """点击"""
    pyautogui.click(x, y, button=button)

def do_mouse_down(x, y, button="left"):
    pyautogui.moveTo(x, y, duration=0)
    pyautogui.mouseDown(button=button)

def do_mouse_up(button="left"):
    pyautogui.mouseUp(button=button)

def do_scroll(amount):
    pyautogui.scroll(amount)

def do_keyboard(text):
    """输入文本（支持中文，通过剪贴板）"""
    if text:
        # 非 ASCII 文本用剪贴板粘贴
        if any(ord(c) > 127 for c in text):
            pyperclip.copy(text)
            pyautogui.hotkey("ctrl", "v")
        else:
            pyautogui.typewrite(text, interval=0.01)

# ============ SocketIO 事件 ============
@socketio.on("connect", namespace="/ctrl")
def on_connect():
    capture.add_client()

@socketio.on("disconnect", namespace="/ctrl")
def on_disconnect():
    capture.remove_client()

@socketio.on("mouse_move", namespace="/ctrl")
def on_mouse_move(data):
    do_mouse_move(data["x"], data["y"])

@socketio.on("mouse_click", namespace="/ctrl")
def on_mouse_click(data):
    btn = data.get("button", "left")
    do_mouse_click(data["x"], data["y"], btn)

@socketio.on("mouse_down", namespace="/ctrl")
def on_mouse_down(data):
    do_mouse_down(data["x"], data["y"], data.get("button", "left"))

@socketio.on("mouse_up", namespace="/ctrl")
def on_mouse_up(data):
    do_mouse_up(data.get("button", "left"))

@socketio.on("scroll", namespace="/ctrl")
def on_scroll(data):
    do_scroll(data["amount"])

@socketio.on("keyboard", namespace="/ctrl")
def on_keyboard(data):
    do_keyboard(data["text"])

@socketio.on("auth", namespace="/ctrl")
def on_auth(data):
    if data.get("token") == TOKEN:
        session["authed"] = True
        emit("auth_ok", {"w": capture.width, "h": capture.height})
    else:
        emit("auth_fail")

# ============ HTTP 路由 ============
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>远程控制</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
html,body{width:100%;height:100%;overflow:hidden;background:#000;touch-action:manipulation;-webkit-tap-highlight-color:transparent;font-family:-apple-system,system-ui,sans-serif}
#app{display:flex;flex-direction:column;width:100%;height:100%}
#screen-area{flex:1;display:flex;align-items:center;justify-content:center;overflow:hidden;position:relative}
#screen{
    display:block;max-width:100%;max-height:100%;
    image-rendering:auto;
    touch-action:none;
}
#toolbar{
    display:flex;align-items:center;gap:8px;padding:10px 12px;
    background:rgba(0,0,0,0.85);backdrop-filter:blur(10px);
    -webkit-backdrop-filter:blur(10px);
    border-top:1px solid rgba(255,255,255,0.1);
    min-height:56px;
}
#kb-input{
    flex:1;height:38px;border:1px solid rgba(255,255,255,0.3);border-radius:8px;
    background:rgba(255,255,255,0.1);color:#fff;padding:0 12px;font-size:15px;
    outline:none;min-width:0;
}
#kb-input:focus{border-color:#4af}
#kb-send{
    height:38px;padding:0 16px;border:none;border-radius:8px;
    background:#4af;color:#000;font-size:15px;font-weight:600;cursor:pointer;
    white-space:nowrap;
}
#kb-send:active{background:#28d}
#mode-btn{
    height:38px;width:38px;border:1px solid rgba(255,255,255,0.3);border-radius:8px;
    background:rgba(255,255,255,0.1);color:#fff;font-size:18px;cursor:pointer;
    display:flex;align-items:center;justify-content:center;
}
#status{
    color:rgba(255,255,255,0.5);font-size:11px;white-space:nowrap;
}
/* 登录遮罩 */
#login{
    position:fixed;top:0;left:0;width:100%;height:100%;
    background:rgba(0,0,0,0.9);display:flex;align-items:center;justify-content:center;
    z-index:9999;flex-direction:column;gap:16px;
}
#login h2{color:#fff;font-size:20px;font-weight:400}
#login input{
    width:200px;height:44px;text-align:center;font-size:24px;letter-spacing:8px;
    border:2px solid rgba(255,255,255,0.3);border-radius:10px;background:rgba(255,255,255,0.1);color:#fff;outline:none;
}
#login input:focus{border-color:#4af}
#login button{
    width:200px;height:44px;border:none;border-radius:10px;background:#4af;color:#000;
    font-size:16px;font-weight:600;cursor:pointer;
}
#login .err{color:#f66;font-size:13px;display:none}
</style>
</head>
<body>
<div id="login">
    <h2>🔐 输入验证码</h2>
    <input type="text" id="token-inp" maxlength="6" inputmode="numeric" pattern="[0-9]*" placeholder="6位数字">
    <button id="token-btn">连接</button>
    <span class="err" id="login-err">验证码错误</span>
</div>
<div id="app" style="display:none">
    <div id="screen-area">
        <canvas id="screen"></canvas>
    </div>
    <div id="toolbar">
        <button id="mode-btn" title="切换只读/控制">🖐</button>
        <input type="text" id="kb-input" placeholder="输入文本后点发送...">
        <button id="kb-send">发送</button>
        <span id="status">等待画面...</span>
    </div>
</div>
<script>
// ========== 全局状态 ==========
var socket = null;
var screenW = 1920, screenH = 1080;
var canvas = document.getElementById("screen");
var ctx = null;
var controlMode = true;  // true=可操作, false=只读
var imgObj = new Image();
var hasFrame = false;
var frameCount = 0;
var lastFpsTime = Date.now();
var fps = 0;

// ========== UI 元素 ==========
var $app = document.getElementById("app");
var $login = document.getElementById("login");
var $tokenInp = document.getElementById("token-inp");
var $tokenBtn = document.getElementById("token-btn");
var $loginErr = document.getElementById("login-err");
var $kbInput = document.getElementById("kb-input");
var $kbSend = document.getElementById("kb-send");
var $modeBtn = document.getElementById("mode-btn");
var $status = document.getElementById("status");

// ========== Socket 连接 ==========
function connectSocket(){
    socket = io("/ctrl", {transports:["polling","websocket"]});

    socket.on("connect", function(){
        // 发送认证
        var token = sessionStorage.getItem("remote_token") || "";
        socket.emit("auth", {token: token});
    });

    socket.on("auth_ok", function(data){
        screenW = data.w;
        screenH = data.h;
        $login.style.display = "none";
        $app.style.display = "flex";
        sessionStorage.setItem("remote_token", $tokenInp.value);
        resizeCanvas();
    });

    socket.on("auth_fail", function(){
        $loginErr.style.display = "block";
        sessionStorage.removeItem("remote_token");
    });

    socket.on("frame", function(data){
        var blob = new Blob([data], {type:"image/jpeg"});
        var url = URL.createObjectURL(blob);
        imgObj.onload = function(){
            if(ctx){
                var cw = canvas.width, ch = canvas.height;
                ctx.drawImage(imgObj, 0, 0, cw, ch);
            }
            URL.revokeObjectURL(url);
            hasFrame = true;
            frameCount++;
            // FPS 统计
            var now = Date.now();
            if(now - lastFpsTime >= 2000){
                fps = Math.round(frameCount / ((now - lastFpsTime) / 1000));
                frameCount = 0;
                lastFpsTime = now;
                $status.textContent = fps + "fps | " + screenW + "x" + screenH;
            }
        };
        imgObj.src = url;
    });

    socket.on("disconnect", function(){
        $status.textContent = "连接断开，重连中...";
    });
}

// ========== Canvas 初始化 ==========
function resizeCanvas(){
    var area = document.getElementById("screen-area");
    var aw = area.clientWidth;
    var ah = area.clientHeight;
    var scale = Math.min(aw / screenW, ah / screenH);
    canvas.width = Math.floor(screenW * scale);
    canvas.height = Math.floor(screenH * scale);
    ctx = canvas.getContext("2d");
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "medium";
}

window.addEventListener("resize", resizeCanvas);

// ========== 触摸 → 鼠标 ==========
var touchState = {active:false, startX:0, startY:0, startTime:0, moved:false, longPress:false, longTimer:null, lastMoveX:0, lastMoveY:0, prevDist:0};

function getCanvasPos(e){
    var rect = canvas.getBoundingClientRect();
    var touch = e.touches[0] || e.changedTouches[0];
    return {
        x: (touch.clientX - rect.left) / rect.width * screenW,
        y: (touch.clientY - rect.top) / rect.height * screenH
    };
}

function getTwoFingerDist(e){
    if(e.touches.length < 2) return 0;
    var dx = e.touches[0].clientX - e.touches[1].clientX;
    var dy = e.touches[0].clientY - e.touches[1].clientY;
    return Math.sqrt(dx*dx + dy*dy);
}

canvas.addEventListener("touchstart", function(e){
    if(!controlMode) return;
    e.preventDefault();
    if(e.touches.length === 2){
        // 双指：记录初始距离用于滚轮
        touchState.prevDist = getTwoFingerDist(e);
        touchState.active = false; // 不是鼠标操作
        return;
    }
    var pos = getCanvasPos(e);
    touchState.active = true;
    touchState.startX = pos.x;
    touchState.startY = pos.y;
    touchState.startTime = Date.now();
    touchState.moved = false;
    touchState.longPress = false;
    // 长按检测 (600ms)
    clearTimeout(touchState.longTimer);
    touchState.longTimer = setTimeout(function(){
        if(!touchState.moved && touchState.active){
            touchState.longPress = true;
            socket.emit("mouse_click", {x:Math.round(touchState.startX), y:Math.round(touchState.startY), button:"right"});
            // 震动反馈（如果支持）
            if(navigator.vibrate) navigator.vibrate(30);
        }
    }, 600);
    socket.emit("mouse_down", {x:Math.round(pos.x), y:Math.round(pos.y), button:"left"});
}, {passive:false});

canvas.addEventListener("touchmove", function(e){
    if(!controlMode) return;
    e.preventDefault();
    if(e.touches.length === 2){
        // 双指滚轮
        var dist = getTwoFingerDist(e);
        if(touchState.prevDist > 0){
            var delta = Math.round((dist - touchState.prevDist) / 10);
            if(Math.abs(delta) >= 1){
                socket.emit("scroll", {amount: delta});
                touchState.prevDist = dist;
            }
        }
        return;
    }
    if(!touchState.active) return;
    var pos = getCanvasPos(e);
    var dx = Math.abs(pos.x - touchState.startX);
    var dy = Math.abs(pos.y - touchState.startY);
    if(dx > 3 || dy > 3){
        touchState.moved = true;
        clearTimeout(touchState.longTimer);
    }
    touchState.lastMoveX = pos.x;
    touchState.lastMoveY = pos.y;
    socket.emit("mouse_move", {x:Math.round(pos.x), y:Math.round(pos.y)});
}, {passive:false});

canvas.addEventListener("touchend", function(e){
    if(!controlMode) return;
    e.preventDefault();
    clearTimeout(touchState.longTimer);
    if(touchState.active && !touchState.longPress && !touchState.moved){
        // 单击
        var pos = getCanvasPos(e);
        socket.emit("mouse_click", {x:Math.round(pos.x), y:Math.round(pos.y), button:"left"});
    }
    socket.emit("mouse_up", {button:"left"});
    touchState.active = false;
}, {passive:false});

// ========== 键盘输入 ==========
$kbSend.addEventListener("click", function(){
    var text = $kbInput.value;
    if(text){
        socket.emit("keyboard", {text:text});
        $kbInput.value = "";
    }
});
$kbInput.addEventListener("keydown", function(e){
    if(e.key === "Enter"){
        $kbSend.click();
    }
});

// ========== 模式切换 ==========
$modeBtn.addEventListener("click", function(){
    controlMode = !controlMode;
    $modeBtn.textContent = controlMode ? "🖐" : "👁";
    $modeBtn.title = controlMode ? "可操作模式" : "只读模式";
    $status.textContent = (controlMode ? "[操作]" : "[只读]") + " | " + fps + "fps";
});

// ========== 登录 ==========
$tokenBtn.addEventListener("click", function(){
    var token = $tokenInp.value.trim();
    if(token.length === 6){
        sessionStorage.setItem("remote_token", token);
        connectSocket();
    }
});
$tokenInp.addEventListener("keydown", function(e){
    if(e.key === "Enter") $tokenBtn.click();
});

// 自动登录（已保存 token）
(function(){
    var saved = sessionStorage.getItem("remote_token");
    if(saved) $tokenInp.value = saved;
})();

</script>
<script src="https://cdn.socket.io/4.7.5/socket.io.min.js"></script>
</body>
</html>"""

@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE, token=TOKEN)

# ============ 获取本机 IP ============
def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0)
        s.connect(("8.8.8.8", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except:
        return "127.0.0.1"


# ============ 弹窗显示 ============
def show_token_popup(ip):
    import tkinter as tk
    from tkinter import font as tkfont
    root = tk.Tk()
    root.title("远程控制")
    root.resizable(False, False)
    root.geometry("340x200+{}+{}".format(
        (root.winfo_screenwidth()-340)//2,
        (root.winfo_screenheight()-200)//2))
    root.attributes("-topmost", True)
    root.configure(bg="#1a1a2e")
    f2 = tkfont.Font(family="Consolas", size=18, weight="bold")
    tk.Label(root, text="手机远程控制", fg="#4af", bg="#1a1a2e", font=("Segoe UI",14,"bold")).pack(pady=(16,6))
    tk.Label(root, text=f"验证码:  {TOKEN}", fg="#fff", bg="#1a1a2e", font=f2).pack()
    tk.Label(root, text=f"http://{ip}:{PORT}", fg="#aaa", bg="#1a1a2e", font=("Segoe UI",11)).pack(pady=(4,0))
    tk.Label(root, text="手机浏览器打开地址 -> 输入验证码", fg="#888", bg="#1a1a2e", font=("Segoe UI",9)).pack(pady=(6,10))
    tk.Button(root, text="关闭窗口(服务继续)", command=root.destroy, bg="#333", fg="#fff", relief="flat").pack(pady=(0,10))
    root.mainloop()

# ============ 主入口 ============
def main():
    ip = get_local_ip()
    info = f"""
{'='*55}
   手机远程控制 - 服务端已启动
{'='*55}
   http://{ip}:{PORT}
   验证码: {TOKEN}
   屏幕: {capture.width}x{capture.height}  |  {FPS_TARGET} fps
   Ctrl+C 停止服务
{'='*55}
"""
    print()
    print("=" * 55)
    print("   📱 手机远程控制电脑 - 服务端已启动")
    print("=" * 55)
    print()
    print(f"   🌐 手机浏览器打开:")
    print(f"      http://{ip}:{PORT}")
    print()
    print(f"   🔑 验证码: {TOKEN}")
    print()
    print(f"   📺 屏幕: {capture.width}x{capture.height}")
    print(f"   🎯 帧率: {FPS_TARGET} fps")
    print()
    print("   💡 操作说明:")
    print("      单击  = 鼠标左键")
    print("      拖动  = 鼠标拖拽")
    print("      长按  = 鼠标右键")
    print("      双指  = 滚轮")
    print("      底部  = 键盘输入")
    print()
    print("   按 Ctrl+C 停止服务")
    print("=" * 55)

    # 写入桌面文件
    try:
        desk = os.path.join(os.path.expanduser("~"), "Desktop", "远程控制.txt")
        with open(desk, "w", encoding="utf-8") as f:
            f.write(f"地址: http://{ip}:{PORT}\n验证码: {TOKEN}")
    except: pass
    # 弹窗（独立线程）
    threading.Thread(target=show_token_popup, args=(ip,), daemon=True).start()
    print(info)
    socketio.run(app, host="0.0.0.0", port=PORT, allow_unsafe_werkzeug=True, debug=False)

if __name__ == "__main__":
    main()
