"""데스크톱 앱 netguard 중 media.classify 가 쓰는 부분만."""
import ipaddress


def ip_allowed(ip):
    return ipaddress.ip_address(ip).is_global


def is_private_literal(host):
    """주소에 IP 가 그대로 적혀 있고 그게 내부망이면 True (DNS 조회 안 함)."""
    try:
        return not ip_allowed(host.strip('[]'))
    except ValueError:
        return False
