"""网易云音乐 weapi 加密协议 —— 自研实现 (零第三方网易云库)。

网易云网页端 weapi 协议核心:
1. 客户端随机生成 16 字节 secret (固定字符集)
2. 明文 payload 先用「预设 key」AES-CBC 加密,再用「secret」AES-CBC 加密 → 得到 params
3. secret 用 RSA 公钥加密 → 得到 encSecKey
4. POST 提交 params + encSecKey

常量来自网易云前端 JS (逆向得到),全网公开。本文件只做纯加密,零网络/IO 依赖,
可通过单元测试独立验证。
"""
import base64
import json
import os
from typing import Any

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

# ===== 协议常量 (来自网易云前端 JS,公开) =====
PRESET_KEY = b"0CoJUm6Qyw8W8jud"  # 第一层 AES key
IV = b"0102030405060708"  # AES-CBC IV
# secret 的字符集 (62 个可见字符)
SECRET_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

# RSA 公钥模数 + 指数 (来自网易云前端 JS core.js 的 publicKey PEM,提取出的 n/e)
# PEM 来源: NeteaseCloudMusicApi/util/crypto.js (全网公开)
RSA_PUB_MODULUS = int(
    "e0b509f6259df8642dbc3566290147"
    "7df22677ec152b5ff68ace615bb7b725"
    "152b3ab17a876aea8a5aa76d2e417629"
    "ec4ee341f56135fccf695280104e0312"
    "ecbda92557c93870114af6c9d05c4f7f"
    "0c3685b7a46bee255932575cce10b424"
    "d813cfe4875d3e82047b97ddef52741d"
    "546b8e289dc6935b3ece0462db0a22b8e7",
    16,
)
RSA_PUB_EXPONENT = 0x10001  # 65537


def _generate_secret(size: int = 16) -> bytes:
    """生成 16 字节随机 secret (字符集限定)。"""
    rand = os.urandom(size)
    return "".join(SECRET_CHARS[b % len(SECRET_CHARS)] for b in rand).encode()


def _aes_cbc_encrypt(plaintext: str, key: bytes) -> str:
    """AES-CBC 加密,返回 base64 字符串。key/IV 均为 16 字节。"""
    cipher = AES.new(key, AES.MODE_CBC, IV)
    encrypted = cipher.encrypt(pad(plaintext.encode("utf-8"), AES.block_size))
    return base64.b64encode(encrypted).decode("ascii")


def _rsa_encrypt(secret: bytes) -> str:
    """RSA 加密 secret,返回 256 字符十六进制字符串。

    网易云的算法:secret 字符串反转后转成整数,直接做 m^e mod n。
    (原始 JS 里就是这样做的,不使用标准 PKCS padding。)
    """
    plaintext_int = int.from_bytes(secret[::-1], "big")
    encrypted_int = pow(plaintext_int, RSA_PUB_EXPONENT, RSA_PUB_MODULUS)
    # 模数 1024 位 = 128 字节 = 256 hex 字符
    return format(encrypted_int, "0>256x")


def weapi_encrypt(payload: dict[str, Any]) -> dict[str, str]:
    """把明文 payload 加密成 weapi 表单。

    返回 {"params": str, "encSecKey": str},可直接作为 POST body (form-encoded)。
    """
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    secret = _generate_secret(16)
    # 两层 AES: 先 preset key,再 secret
    params = _aes_cbc_encrypt(_aes_cbc_encrypt(text, PRESET_KEY), secret)
    enc_sec_key = _rsa_encrypt(secret)
    return {"params": params, "encSecKey": enc_sec_key}


if __name__ == "__main__":
    # 快速自测:只验证不抛异常 + 输出形状正确
    out = weapi_encrypt({"c": "test", "t": "123"})
    assert "params" in out and "encSecKey" in out
    assert len(out["encSecKey"]) == 256, f"encSecKey 长度异常: {len(out['encSecKey'])}"
    assert len(out["params"]) > 0
    print("crypto self-check OK:", {k: v[:16] + "..." for k, v in out.items()})