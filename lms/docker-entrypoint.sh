#!/bin/sh
# 데이터 폴더(instance) 소유권을 app 사용자에게 넘긴 뒤, root 가 아닌 app 사용자로 서버를 실행한다.
set -e
mkdir -p /app/instance
chown -R app:app /app/instance
# 프록시 뒤에서는 waitress 가 X-Forwarded-* 를 지우지 않게 한다 (기본값은 지움). 지우면 app.py 의 ProxyFix 가 읽을 것이 없어
# 접속 IP 가 모두 프록시 주소가 되고(IP 단위 시도 제한을 전원이 같이 쓴다) 문자에 넣는 주소가 http 로 만들어진다.
PROXY=""
[ "${BEHIND_PROXY:-}" = "1" ] && PROXY="--no-clear-untrusted-proxy-headers"
exec setpriv --reuid=app --regid=app --init-groups \
  waitress-serve $PROXY --listen=0.0.0.0:8000 --threads="${WAITRESS_THREADS:-8}" --call app:create_app
