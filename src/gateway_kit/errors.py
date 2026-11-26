"""用户可修复的错误。CLI 打印消息并以 1 退出。"""


class GatewayError(Exception):
    """配置缺失、校验失败或探测失败。"""
