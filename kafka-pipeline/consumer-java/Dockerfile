# Kafka to Elasticsearch consumer. Build stage: Maven compiles and packages one runnable jar
# (the unit tests run in Jenkins' "Build: consumer" stage and with "mvn test"). Run stage: Java 21 runtime only.
FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /build
# Dependencies first, so they stay cached until pom.xml changes
COPY pom.xml .
RUN mvn -B -q dependency:go-offline
COPY src ./src
RUN mvn -B -q package -DskipTests

FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --from=build /build/target/kafka-es-consumer.jar .
# Not root inside the container
RUN useradd --system --no-create-home consumer
USER consumer
ENV JAVA_TOOL_OPTIONS="-Xms64m -Xmx192m"
# The consumer writes /tmp/ready once Kafka has assigned it its partitions
HEALTHCHECK --interval=5s --timeout=3s --retries=60 CMD test -f /tmp/ready
ENTRYPOINT ["java", "-jar", "kafka-es-consumer.jar"]
