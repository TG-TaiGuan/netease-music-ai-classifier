"""crypto.py 回归测试。

这些值是「固定输入 → 固定输出」的黄金样本,用 Node 版 (forge + CryptoJS) 对拍生成。
任何对加密算法或常量的改动都应让这些断言失败 —— 这是自研加密的正确性锚点。
"""
import base64
import json

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from app.netease import crypto


# 固定 secret,与 Node 端对拍时使用
FIXED_SECRET = b"zPiFCUcGAAkARphW"
# Node forge NONE 模式产出的 encSecKey (黄金值)
NODE_ENC_SECKEY = (
    "63920f8319eab586b297f9a17e4934a9947ee9c53f034fec4fef59beb01ce33a"
    "51d3192aab4fdcca572fef9f0180d4aff6e1a6d4e6dde2c5ee1263f488ba3f45"
    "260902967d77381a9218a34431c8cd038127cdd6311fc1a5496f5f2aca756c5"
    "1dc1f96bf49e64a24f49bc0313c593ff3985d290ee152c6d0433c042bc7e61b05"
)
# Node CryptoJS 产出的 params (payload={"c":"test","t":"123"})
NODE_PARAMS = "Cmw1fmqtlctT579akWER4xYQrhIvXOOGaISquK2C542hlMBKNdTSkxbnKN+CfvpN"


def test_rsa_matches_node():
    """Python 的 m^e mod n 必须等于 Node forge NONE 模式输出。"""
    m = int.from_bytes(FIXED_SECRET[::-1], "big")
    c = pow(m, crypto.RSA_PUB_EXPONENT, crypto.RSA_PUB_MODULUS)
    assert format(c, "0>256x") == NODE_ENC_SECKEY


def test_aes_matches_node():
    """双层 AES-CBC 必须等于 Node CryptoJS 输出。"""
    text = json.dumps({"c": "test", "t": "123"}, separators=(",", ":"))
    out = crypto._aes_cbc_encrypt(
        crypto._aes_cbc_encrypt(text, crypto.PRESET_KEY), FIXED_SECRET
    )
    assert out == NODE_PARAMS


def test_encseckey_length():
    out = crypto.weapi_encrypt({"x": 1})
    assert len(out["encSecKey"]) == 256
    assert len(out["params"]) > 0


def test_randomness():
    """同一 payload 两次加密,params 必须不同 (因为 secret 随机)。"""
    a = crypto.weapi_encrypt({"x": 1})
    b = crypto.weapi_encrypt({"x": 1})
    assert a["params"] != b["params"]


if __name__ == "__main__":
    test_rsa_matches_node()
    test_aes_matches_node()
    test_encseckey_length()
    test_randomness()
    print("[OK] crypto tests passed")
