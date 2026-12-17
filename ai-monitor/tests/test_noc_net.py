"""NOC 네트워크 탭: 서비스가 어떤 망(대역)에 묶였는지 읽어 내는 규칙."""

from ai_monitor import noc_net


def _svc(name, vips, targets=()):
    return {
        "Spec": {
            "Name": name,
            "TaskTemplate": {"Networks": [{"Target": t} for t in targets]},
        },
        "Endpoint": {"VirtualIPs": [{"NetworkID": n, "Addr": a} for n, a in vips]},
    }


def test_swarm_groups_services_by_subnet_index():
    services = [
        _svc("gamenuri_user-svc", [("N-BACK", "10.11.1.5/24"), ("N-DB", "10.11.3.7/24")]),
        _svc("gamenuri_frontend", [("N-FRONT", "10.11.0.3/24"), ("N-BACK", "10.11.1.9/24")]),
        _svc("gamenuri_mariadb-pr", [("N-DB", "10.11.3.2/24")]),
    ]
    out = noc_net.from_services(services, "gamenuri")
    nets = {n["id"]: n for n in out["nets"]}
    assert out["mode"] == "swarm"
    assert [n["id"] for n in out["nets"]] == ["front", "back", "db"]  # 정해진 순서
    assert nets["back"]["members"] == ["frontend", "user-svc"]
    assert nets["db"]["internal"] is True and nets["front"]["internal"] is False
    assert nets["db"]["subnet"] == "10.11.3.0/24"
    assert set(out["services"]["user-svc"]) == {"back", "db"}


def test_swarm_fills_missing_vip_from_task_networks():
    """VIP 가 없는 서비스(dnsrr)도 TaskTemplate.Networks 의 망 ID 로 소속을 안다."""
    services = [
        _svc("gamenuri_user-svc", [("N-DB", "10.11.3.7/24")]),
        _svc("gamenuri_kafka1", [], targets=["N-DB"]),
    ]
    out = noc_net.from_services(services, "gamenuri")
    assert out["services"]["kafka1"] == ["db"]


def test_swarm_unknown_and_ingress_subnets_are_kept_not_dropped():
    services = [
        _svc("gamenuri_frontend", [("N-ING", "10.0.0.8/24"), ("N-DEV", "10.20.30.4/24")]),
    ]
    out = noc_net.from_services(services, "gamenuri")
    names = {n["name"] for n in out["nets"]}
    assert "ingress" in names and "기타 10.20.30.0/24" in names


def test_single_reads_network_names_from_containers():
    containers = [
        {
            "Names": ["/gamenuri-compose-user-svc-1"],
            "Labels": {"com.docker.compose.service": "user-svc"},
            "NetworkSettings": {
                "Networks": {
                    "gamenuri-compose_back-net": {"IPAddress": "172.20.1.4"},
                    "gamenuri-compose_db-net": {"IPAddress": "172.20.3.4"},
                    "bridge": {"IPAddress": "172.17.0.2"},
                }
            },
        }
    ]
    out = noc_net.from_containers(containers)
    ids = {n["id"]: n for n in out["nets"]}
    assert out["mode"] == "single" and out["services"]["user-svc"][:2] == ["back", "db"]
    assert ids["back"]["subnet"] == "172.20.1.0/24" and ids["back"]["members"] == ["user-svc"]
    assert "obridge" in ids  # 이름을 모르는 망도 버리지 않는다


def test_network_without_docker_host_says_so(monkeypatch):
    import asyncio

    monkeypatch.setattr(noc_net, "_cache", {"at": 0.0, "data": None})
    monkeypatch.setattr(noc_net.get_settings(), "docker_host", "", raising=False)
    out = asyncio.run(noc_net.network())
    assert out["mode"] == "none" and out["nets"] == [] and out["note"]
