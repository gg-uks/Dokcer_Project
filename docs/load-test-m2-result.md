# M2: ES(힙 2g)·Kafka 브로커(힙 1g) 운영 힙 측정 (50명, 15분)

측정 환경: 4 vCPU / 9.2GiB VM(KVM, i7-10700F 호스트), 단일 노드 swarm, 부하 생성기(Locust 1 프로세스) 같은 VM.
나머지 서비스는 LITE 설정(도메인 서비스 256MiB·복제본 1). 한계 메모리만 ES 3072M, kafka1 1600M으로 올림.

## 50명 부하 결과
RPS 64.5 / p50 70ms / p95 780ms / p99 1100ms / 오류 0% (통과). OOM·재시작 없음.

## Elasticsearch (힙 2g, 한계 3072Mi)
| 항목 | 값 |
|---|---|
| 힙 사용률 | 평균 31.8% · 최대 60% (최대 1,246MiB / 2,048MiB) |
| 부하 전(안정화) | 41% (874MiB) |
| 부하 뒤(회복) | 18% (386MiB) |
| GC | 15분 동안 7회, 누적 993ms (평균 약 140ms/회) |
| 컨테이너 메모리 | 평균 2,192MiB · 최대 2,578MiB (한계의 84%) |
| 최대 코어 | 0.34 |

## Kafka 브로커 kafka1 (힙 1g, 한계 1600Mi)
jstat은 JRE 이미지에 없어 GC 로그(kafkaServer-gc.log)로 측정.
| 항목 | 값 |
|---|---|
| GC 직후 힙(살아 있는 데이터) | 약 157MiB |
| GC 직전 힙 최대 | 763MiB / 1,024MiB |
| GC | 15분 동안 Young 2회, Full GC 0회 |
| 컨테이너 메모리 | 평균 878MiB · 최대 972MiB (한계의 61%) |
| 최대 코어 | 0.20 |

## data2(ES + Kafka 브로커 + 부속) 6GB 판단 (cAdvisor·Alloy·portainer-agent 포함으로 수정)
data2 구성: elasticsearch, kafka2, mongo-se1, monstache, es-users-sync, kafka-exporter, connect-exporter, mongodb-exporter
+ 모든 워커에 뜨는 cadvisor, alloy, portainer-agent.
| 컨테이너 | 최대 메모리(MiB) | 근거 |
|---|---|---|
| elasticsearch | 2,578 | M2 측정 (힙 2g) |
| kafka2 | 972 | kafka1 M2 측정 (힙 1g)으로 대신함 |
| mongo-se1 | 417 | B 측정 |
| monstache·es-users-sync·exporter 3개 | 약 100 | B 측정·가정 |
| cadvisor | 372 | 개발 스택 측정 (이 환경에서는 못 잼, 설계 limit 256Mi보다 큼) |
| alloy | 150 | 가정 |
| portainer-agent | 30 | 가정 |
| 합계 | 약 4,620 | |

- 합계 + OS·Docker 0.5GB = 약 5.0GB
- 계획서 공식 (합계 + 0.5GB) × 1.4 (Kafka·Mongo 포함 VM) = 약 7.0GB → 6GB 초과
- × 1.3 로 보면 약 6.5GB → 6GB 초과
- 여유 없이 실제 사용만 보면 5.0GB로 6GB 안에는 들어가지만 여유가 1GB뿐이다.
- 합계의 약 12%(cadvisor·alloy·portainer-agent 552MiB)는 이 환경에서 직접 못 잰 값이다.

참고: Kafka는 힙 1g 중 GC 직후 157MiB만 쓴다. 힙을 512m로 줄이면 data2 합계가 더 줄어든다(재측정 필요).
