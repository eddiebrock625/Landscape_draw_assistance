"""
一键启动脚本：启动本地电脑计算服务，并自动打印本机局域网地址供手机远程访问。
"""

import socket
import uvicorn


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


if __name__ == "__main__":
    ip = get_lan_ip()
    port = 8000
    print("=" * 60)
    print("  园林国标制图 & 保姆级手绘助手 MVP 已启动")
    print(f"  电脑访问地址: http://127.0.0.1:{port}")
    print(f"  手机访问地址: http://{ip}:{port}")
    print("  测试模型目录: D:\\draw\\园林制图\\TEST")
    print("=" * 60)
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=False)
