import re
import unittest
from pathlib import Path

from render import compose_image, render

STACK = Path(__file__).resolve().parents[1] / "docker-stack.yml"


class NetworkPolicyTest(unittest.TestCase):
    def test_modes(self):
        for mode in ("compose", "swarm"):
            with self.subTest(mode=mode):
                spec, prom, jobs = render(mode)
                services = spec["services"]
                self.assertNotIn("swarm-cronjob", services)
                self.assertIn("backup", jobs)
                self.assertEqual(
                    len(spec["networks"]), 7
                )  # 6개 + sock-net (조치 · 멈춤 감지용 읽기 전용 프록시 망)
                self.assertTrue(spec["networks"]["db-net"]["internal"])
                self.assertNotIn("db-net", services["frontend"]["networks"])
                self.assertNotIn("ports", services["mariadb-pr"])
                self.assertNotIn("ports", services["event-svc"])
                self.assertIn("egress-net", services["ai-monitor"]["networks"])
                self.assertIn(
                    "db-net", services["ai-monitor"]["networks"]
                )  # 가격 이상값 점검 → mariadb-re
                self.assertIn("loki", services)
                self.assertIn("alloy_config", spec["configs"])
                # DB · 입구 모니터링 (07 데이터베이스)
                self.assertIn("mon-net", services["backup"]["networks"])  # → pushgateway
                self.assertIn("egress-net", services["blackbox-exporter"]["networks"])
                for name in ("elasticsearch-exporter", "valkey-exporter"):
                    self.assertIn("db-net", services[name]["networks"])
                probe = next(j for j in prom["scrape_configs"] if j["job_name"] == "blackbox-https")
                self.assertEqual(
                    probe["static_configs"][0]["targets"],
                    ["https://192.168.0.244/"],  # compose: node0 HAProxy · swarm: app1 HAProxy
                )
                if mode != "compose":
                    self.assertEqual(services["ai-monitor"]["ports"][0]["published"], 8001)
                    self.assertEqual(services["ai-monitor"]["ports"][0]["mode"], "host")
                vip = next(j for j in prom["scrape_configs"] if j["job_name"] == "blackbox-vip")
                own = [
                    c["labels"]["name"]
                    for c in vip["static_configs"]
                    if c["labels"]["own"] == "true"
                ]
                self.assertEqual(
                    own, ["Single 입구 VIP .244" if mode == "compose" else "Swarm 입구 VIP .244"]
                )
                if mode == "compose":
                    self.assertNotIn("deploy", services["frontend"])
                    self.assertIn("frontend2", services)
                    haproxy = services["haproxy"]
                    self.assertEqual(
                        haproxy["ports"], ["192.168.0.244:80:80", "192.168.0.244:443:443"]
                    )
                    self.assertEqual(haproxy["networks"], ["front-net"])
                    self.assertIn("../.tls/gamenuri.store.pem", haproxy["volumes"][1])
                    self.assertEqual(services["backup"]["profiles"], ["jobs"])
                    self.assertEqual(
                        services["mongodb-pr"]["secrets"][1]["source"], "mongo_keyfile_restricted"
                    )
                    self.assertNotIn("grafana", services)  # 관제 화면은 ai-monitor(NOC)
                    self.assertEqual(services["ai-monitor"]["ports"], ["127.0.0.1:8001:8000"])
                    self.assertNotIn("portainer-agent", services)
                    self.assertNotIn("hostname", services["alloy"])
                else:
                    self.assertNotIn("haproxy", services)
                    self.assertEqual(services["frontend"]["ports"][0]["mode"], "host")
                    self.assertEqual(
                        services["frontend"]["deploy"]["update_config"]["order"], "stop-first"
                    )
                    self.assertEqual(
                        spec["networks"]["kafka-net"]["driver_opts"]["encrypted"], "true"
                    )
                    # docker stack 은 ipam 의 gateway 를 거부한다 (additional property 'gateway')
                    for net in spec["networks"].values():
                        self.assertNotIn("gateway", net["ipam"]["config"][0])
                    self.assertEqual(
                        services["backup"]["deploy"]["placement"]["constraints"],
                        ["node.hostname == data3"],
                    )
                    self.assertEqual(services["alloy"]["deploy"]["mode"], "global")
                    self.assertNotIn("placement", services["alloy"]["deploy"])
                    self.assertEqual(
                        services["loki"]["deploy"]["placement"]["constraints"],
                        ["node.hostname == mon1"],
                    )


class ImageTagTest(unittest.TestCase):
    IMAGES = [
        "backend",
        "collector",
        "refiner",
        "ai-monitor",
        "frontend",
        "kafka-connect",
        "ops-tools",
        "cadvisor",
        "monstache",
    ]

    def test_required_messages_have_no_hyphen(self):
        # docker stack(29.10)은 ${X:?…} 안내 문구 속 '-' 를
        # 기본값 문법으로 읽어 이미지 태그를 깨뜨린다
        text = STACK.read_text(encoding="utf-8")
        bad = [m for m in re.findall(r"\$\{[A-Za-z_]+:\?([^}]*)\}", text) if "-" in m]
        self.assertEqual(bad, [])

    def test_per_image_tag(self):
        for mode in ("compose", "swarm"):
            services = render(mode)[0]["services"]
            for name, svc in services.items():
                m = re.search(r"/gamenuri/([a-z-]+):(.*)$", svc.get("image", ""))
                if not m or m.group(1) in ("elasticsearch", "kibana", "socket-proxy"):
                    continue
                with self.subTest(mode=mode, service=name):
                    self.assertIn(m.group(1), self.IMAGES)
                    var = m.group(1).upper().replace("-", "_") + "_TAG"
                    head = "${" + var + (":-${TAG:?" if mode == "compose" else ":?")
                    self.assertTrue(m.group(2).startswith(head), m.group(2))

    def test_compose_image(self):
        self.assertEqual(
            compose_image("r/gamenuri/backend:${BACKEND_TAG:?msg}"),
            "r/gamenuri/backend:${BACKEND_TAG:-${TAG:?TAG 를 지정 (예 sha 7자 · 1.0.0). "
            "이미지별로는 BACKEND_TAG=1.0.1 처럼}}",
        )


class Node0ExporterTest(unittest.TestCase):
    """node0 node_exporter 는 egress-net 게이트웨이에만 연다.

    Prometheus 대상이 그 주소와 같아야 한다."""

    def test_compose_node_target_is_egress_gateway(self):
        spec, prom, _ = render("compose")
        gw = spec["networks"]["egress-net"]["ipam"]["config"][0]["gateway"]
        node = next(j for j in prom["scrape_configs"] if j["job_name"] == "node")
        targets = [t for c in node["static_configs"] for t in c["targets"]]
        self.assertEqual(targets, [gw + ":9100"])
        self.assertFalse(gw.startswith("192.168."), "node_exporter 를 LAN 주소에 열면 안 된다")


class SingleEntryProbeTest(unittest.TestCase):
    """Single(node0) 은 HAProxy 가 node0 안에 있다.

    입구 감시는 node0 만, Swarm 게이트웨이는 보지 않는다."""

    def test_compose_https_probe_is_node0_haproxy(self):
        _, prom, _ = render("compose")
        job = next(j for j in prom["scrape_configs"] if j["job_name"] == "blackbox-https")
        targets = [t for c in job["static_configs"] for t in c["targets"]]
        self.assertEqual(targets, ["https://192.168.0.244/"])

    def test_swarm_https_probe_is_app1_haproxy(self):
        _, prom, _ = render("swarm")
        job = next(j for j in prom["scrape_configs"] if j["job_name"] == "blackbox-https")
        self.assertEqual(
            [t for c in job["static_configs"] for t in c["targets"]], ["https://192.168.0.244/"]
        )

    def test_swarm_nodes_have_no_missing_vm(self):
        _, prom, _ = render("swarm")
        job = next(j for j in prom["scrape_configs"] if j["job_name"] == "node")
        names = {c["labels"]["instance"] for c in job["static_configs"]}
        self.assertFalse(names & {"backup", "gw-a", "gw-b"})  # 아직 없는 VM 은 감시하지 않는다
        self.assertEqual(len(names), 10)


class FrontProbeTest(unittest.TestCase):
    """프론트 nginx(/nginx-health) · /api 전달(/api/health) 탐침 — 환경별 frontend 주소."""

    def _targets(self, mode, name):
        _, prom, _ = render(mode)
        job = next(j for j in prom["scrape_configs"] if j["job_name"] == name)
        return [t for c in job["static_configs"] for t in c["targets"]]

    def test_compose_probes_node0_frontends(self):
        self.assertEqual(
            self._targets("compose", "blackbox-front"),
            ["http://192.168.0.244:8081/nginx-health", "http://192.168.0.244:8082/nginx-health"],
        )
        self.assertEqual(
            self._targets("compose", "blackbox-router"),
            ["http://192.168.0.244:8081/api/health", "http://192.168.0.244:8082/api/health"],
        )

    def test_swarm_probes_app_nodes(self):
        self.assertEqual(
            self._targets("swarm", "blackbox-router"),
            ["http://192.168.0.244:8080/api/health", "http://192.168.0.245:8080/api/health"],
        )


class OwnVipOnlyTest(unittest.TestCase):
    """VIP 탐침은 자기 환경 것만 — 꺼진 다른 환경 VIP 를 매번 두드려 오류 로그가 쌓이지 않게."""

    def test_each_mode_probes_only_its_vip(self):
        for mode, ip in (
            ("compose", "192.168.0.244"),
            ("swarm", "192.168.0.244"),
        ):  # swarm 입구 = app1 HAProxy
            _, prom, _ = render(mode)
            job = next(j for j in prom["scrape_configs"] if j["job_name"] == "blackbox-vip")
            targets = [t for c in job["static_configs"] for t in c["targets"]]
            self.assertEqual(targets, [f"https://{ip}/"], mode)


class SingleServiceDownRuleTest(unittest.TestCase):
    """ServiceDownSingle 이 빼는 서비스 = Swarm 에만 있는 서비스.

    다르면 Single 에서 잘못된 경보가 울린다."""

    def test_excludes_exactly_swarm_only_services(self):
        import pathlib

        import yaml

        deploy = pathlib.Path(__file__).resolve().parents[1]
        stack = set(yaml.safe_load((deploy / "docker-stack.yml").read_text())["services"])
        single = set(render("compose")[0]["services"])
        rules = (deploy / "config/prometheus/rules/platform.rules.yml").read_text()
        want = "|".join(sorted(stack - single))
        self.assertIn(f'service!~"{want}"', rules, f"Swarm 전용 서비스가 바뀜 → 규칙을 {want} 로")


class SingleActionProxyTest(unittest.TestCase):
    """Single 의 Slack 조치는 socket-proxy 를 거친다 — ai-monitor 에 Docker 소켓 직접 연결 금지."""

    def test_compose_uses_restricted_proxy(self):
        services = render("compose")[0]["services"]
        proxy, aim = services["socket-proxy"], services["ai-monitor"]
        self.assertIn("/var/run/docker.sock:/var/run/docker.sock:ro", proxy["volumes"])
        self.assertTrue(proxy["read_only"])
        self.assertEqual(proxy["networks"], ["sock-net"])
        self.assertFalse(any("docker.sock" in str(v) for v in aim.get("volumes", [])))
        self.assertEqual(aim["environment"]["DOCKER_HOST"], "tcp://socket-proxy:2375")
        self.assertEqual(aim["environment"]["ACTION_MODE"], "compose")
        post = [c for c in proxy["command"] if c.startswith("-allowPOST=")]
        self.assertEqual(len(post), 1)
        self.assertTrue(
            post[0].endswith("/(restart|start)$$")
        )  # 재시작 · 꺼진 것 시작만 ($$ = 파일 안의 $ 하나)
        get = [c for c in proxy["command"] if c.startswith("-allowGET=")][0]
        self.assertIn("events", get)  # 컨테이너 멈춤 바로 감지 (읽기 전용)
        self.assertNotIn("create", get + post[0])
        for bad in ("mariadb", "mongo", "kafka1", "prometheus"):
            self.assertNotIn(bad, aim["environment"]["ACTION_SERVICES"].split(","))

    def test_compose_python_images_use_init(self):
        services = render("compose")[0]["services"]
        for name in ("refiner", "ai-monitor", "price-svc"):
            self.assertTrue(
                services[name].get("init"), name
            )  # 종료 신호가 PID 1 에서 무시되지 않게
        self.assertNotIn("init", services["mariadb-pr"])  # 외부 이미지는 그대로

    def test_swarm_proxy_is_read_only_on_manager(self):
        out = render("swarm")[0]
        services, aim = out["services"], out["services"]["ai-monitor"]
        proxy = services["socket-proxy"]
        # task 목록은 manager 에게만 묻는다 · 쓰기는 서비스 update(재시작 · 개수) 하나뿐
        self.assertEqual(proxy["deploy"]["placement"]["constraints"], ["node.role == manager"])
        self.assertIn("/var/run/docker.sock:/var/run/docker.sock:ro", proxy["volumes"])
        self.assertTrue(proxy["read_only"])
        self.assertEqual(proxy["networks"], ["sock-net"])
        post = [c for c in proxy["command"] if c.startswith("-allowPOST=")]
        self.assertEqual(len(post), 1)
        self.assertTrue(post[0].endswith("services/[a-zA-Z0-9_.-]+/update$$"))
        for bad in ("create", "delete", "exec", "containers", "secrets", "swarm"):
            self.assertNotIn(bad, post[0])
        get = [c for c in proxy["command"] if c.startswith("-allowGET=")][0]
        self.assertIn("tasks", get)
        self.assertIn("services", get)
        self.assertNotIn("containers", get)  # 컨테이너 상세 · 로그 · exec 는 안 보여 준다
        self.assertNotIn("events", get)
        # ai-monitor 는 소켓을 직접 갖지 않고 프록시만 본다
        self.assertFalse(any("docker.sock" in str(v) for v in aim.get("volumes", [])))
        self.assertEqual(aim["environment"]["DOCKER_HOST"], "tcp://socket-proxy:2375")
        self.assertEqual(aim["environment"]["SWARM_EVENTS"], "true")
        self.assertIn("sock-net", aim["networks"])
        # 인터넷 안 되는 암호화 내부망, 이 두 서비스만
        net = out["networks"]["sock-net"]
        self.assertTrue(net["internal"])
        self.assertEqual(net["driver"], "overlay")
        self.assertEqual(net["driver_opts"]["encrypted"], "true")
        members = [n for n, s in services.items() if "sock-net" in s.get("networks", [])]
        self.assertEqual(sorted(members), ["ai-monitor", "socket-proxy"])

    def test_compose_has_no_swarm_events_flag(self):
        env = render("compose")[0]["services"]["ai-monitor"]["environment"]
        self.assertNotIn("SWARM_EVENTS", env)


if __name__ == "__main__":
    unittest.main()
