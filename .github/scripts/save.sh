#!/usr/bin/env bash
# Uloží nájdené inzeráty späť do repozitára (volá sa po každom zbere).
set -u
git config user.name "realitny-bot"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add data docs
if git diff --cached --quiet; then
  echo "Žiadne zmeny — nič na uloženie."
  exit 0
fi
git commit -m "Aktualizácia inzerátov ($1, $(date -u '+%Y-%m-%d %H:%M UTC'))"
for i in 1 2 3; do
  git pull --rebase -X theirs origin "${GITHUB_REF_NAME}" && git push && exit 0
  sleep 5
done
echo "⚠ Uloženie zlyhalo."
exit 1
