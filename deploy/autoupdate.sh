#!/bin/sh
# Автооновлення: є новий коміт у main на GitHub — забираємо його і викатуємо так само, як deploy/deploy.sh
# (бекап БД, збірка, перезапуск, перевірка старту — deploy/server_update.sh). Нічого нового — тихо виходимо.
# Ставиться один раз (з папки бота на сервері):
#   (crontab -l 2>/dev/null; echo "*/2 * * * * $(pwd)/deploy/autoupdate.sh >> $(pwd)/autoupdate.log 2>&1") | crontab -
# Лог: tail autoupdate.log      Зняти: crontab -e і видалити рядок
# .env, data/ і бекапи git не чіпає (вони в .gitignore / поза репозиторієм).
cd "$(dirname "$0")/.." || exit 1
BRANCH=${AUTOUPDATE_BRANCH:-main}
[ -f .autoupdate.lock ] && exit 0  # попереднє оновлення ще збирається
git fetch -q origin "$BRANCH" || exit 0  # GitHub недоступний — спробуємо за 2 хв
NEW=$(git rev-parse "origin/$BRANCH")
[ "$(git rev-parse HEAD)" = "$NEW" ] && exit 0
touch .autoupdate.lock
trap 'rm -f .autoupdate.lock' EXIT
echo "$(date '+%F %T') оновлення $(git rev-parse --short HEAD) -> $(git rev-parse --short "$NEW")"
# reset, а не pull: файли могли прийти й через deploy/deploy.sh (git archive) — локальних правок тут не буває
git reset -q --hard "$NEW" || { echo "git reset не вдався"; exit 1; }
git rev-parse --short HEAD > REVISION
if sh deploy/server_update.sh; then
    echo "$(date '+%F %T') готово: $(git log -1 --format='%h %s')"
else
    echo "$(date '+%F %T') ПОМИЛКА викатки $(git rev-parse --short HEAD) — дивись вивід вище"
fi
