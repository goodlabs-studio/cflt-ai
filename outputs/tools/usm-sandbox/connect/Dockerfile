# Adds the datagen source connector (Confluent Hub, public download at build time only).
FROM confluentinc/cp-server-connect:8.1.6
RUN confluent-hub install --no-prompt confluentinc/kafka-connect-datagen:latest
