FROM alpine:3.22

ARG TUNNEL_UID
ARG TUNNEL_GID

RUN apk add --no-cache openssh-client-default \
    && printf 'slotlock:x:%s:\n' "$TUNNEL_GID" >> /etc/group \
    && printf 'slotlock:x:%s:%s:SlotLock tunnel:/home/slotlock:/sbin/nologin\n' "$TUNNEL_UID" "$TUNNEL_GID" >> /etc/passwd \
    && mkdir -p /home/slotlock/.ssh \
    && chown -R "$TUNNEL_UID:$TUNNEL_GID" /home/slotlock

USER slotlock
ENTRYPOINT ["ssh"]
