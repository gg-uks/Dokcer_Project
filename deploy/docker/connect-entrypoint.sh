#!/bin/bash
# infra/kafka/connect-distributed.properties.example 과 같은 값으로 설정 파일을 만들고 Connect 를 띄운다.
set -euo pipefail
CFG=/tmp/connect-distributed.properties
cat > "$CFG" <<PROPS
bootstrap.servers=${CONNECT_BOOTSTRAP:-kafka1:9092,kafka2:9092,kafka3:9092}
group.id=gamenuri-connect
key.converter=org.apache.kafka.connect.storage.StringConverter
value.converter=org.apache.kafka.connect.json.JsonConverter
value.converter.schemas.enable=false
config.storage.topic=connect-configs
offset.storage.topic=connect-offsets
status.storage.topic=connect-status
config.storage.replication.factor=${CONNECT_RF:-3}
offset.storage.replication.factor=${CONNECT_RF:-3}
status.storage.replication.factor=${CONNECT_RF:-3}
listeners=http://0.0.0.0:8083
rest.advertised.host.name=${CONNECT_ADVERTISED_HOST:-$(hostname -i | awk '{print $1}')}
rest.advertised.port=8083
plugin.path=/opt/kafka-plugins
offset.flush.interval.ms=10000
scheduled.rebalance.max.delay.ms=60000
PROPS
exec /opt/kafka/bin/connect-distributed.sh "$CFG"
