# LOCAL-TEST natif sur Ubuntu 22.04

Ce profil prépare une pile locale indépendante sous `/srv/garagetech-local-test`. Il conserve Apache/DEV sur le port 80, OFFICE sur le port 8443 et le tunnel Oracle TEST sur le port 9444. Le point d'entrée HTTPS LOCAL-TEST est Nginx lié uniquement à `127.0.0.1:8444`, à l'adresse `https://vicartech-local.localhost:8444`. Ces ports permettent à OFFICE et LOCAL-TEST de fonctionner simultanément. Ne modifiez pas OFFICE pour configurer LOCAL-TEST.

## État relevé le 3 décembre 2026

- PHP CLI 8.3.37 et extensions Laravel requises sont installés.
- PHP-FPM 8.3.37 est installé et son service standard est actif avec le pool `www`. Ce pool et l'unité standard ne doivent être ni modifiés, ni rechargés pour LOCAL-TEST.
- Apache est actif sur le port 80 et utilise le module PHP Apache. Il ne doit pas être arrêté, désinstallé ou reconfiguré.
- MariaDB 10.6.23 écoute sur `127.0.0.1:3306`; LOCAL-TEST doit créer huit bases neuves préfixées `vicartech_local_test_` et des comptes dédiés sans toucher aux bases existantes.
- Nginx et `age` ne sont pas installés. La simulation APT annonce dix nouveaux paquets, zéro mise à niveau et zéro suppression.
- L'exécution Codex ne peut pas voir complètement le socket Docker ni les sockets réseau sans droits privilégiés. Avant installation et démarrage, l'opérateur doit lancer les commandes de pré-vérification ci-dessous dans un terminal local.

Les versions Oracle TEST viennent du runbook versionné et ne sont pas vérifiées par SSH dans cette phase. Ubuntu local reste 22.04 et MariaDB local 10.6; la parité exacte avec Oracle TEST n'est donc pas garantie.

## Contrôles opérateur avant installation

Dans un terminal Ubuntu, exécuter et conserver les sorties non sensibles :

```bash
sudo bash infrastructure/local-test/scripts/preflight-host.sh
sudo dpkg --audit
sudo apt-get -s install --no-install-recommends nginx age acl
```

Confirmer que le port 8444 est libre, qu'Apache demeure le propriétaire attendu du port 80, que les services DEV attendus sont intacts et que la transaction APT ne met à niveau ni ne supprime aucun paquet utilisé par DEV. OFFICE peut conserver le port 8443 et le tunnel Oracle TEST le port 9444. Ces précontrôles ne requièrent pas que Docker soit actif et n'interrogent pas Docker. Le script `scripts/install-nginx-safe.sh` refait la simulation, refuse une politique locale `policy-rc.d` préexistante qu'il ne peut pas composer sans risque et bloque le démarrage du service `nginx` durant l'installation. Il n'arrête ni ne modifie Apache.

Lancer ensuite manuellement :

```bash
sudo bash infrastructure/local-test/scripts/install-nginx-safe.sh
```

Le paquet Nginx standard est installé mais son unité standard reste désactivée. Le profil utilise une unité distincte `vicartech-local-test-nginx.service` et une configuration dédiée, sans inclure `/etc/nginx/sites-enabled` et sans écouter sur le port 80. La configuration est testée avant activation.

## Arborescence et séparation

```text
/srv/garagetech-local-test/
  releases/<release-id>/services/<service>-service/
  releases/<release-id>/frontend/
  apps/<service> -> release active
  current -> release active
  shared/storage/<service>/
  shared/logs/<service>/
  backups/
/etc/vicartech-local-test/
  database/<service>.env       # credentials SQL distincts
  services/<service>.env
  keys/<service>/              # clés HMAC lisibles par le service concerné
  pki/                         # CA, certificats et clés LOCAL-TEST seulement
  nginx.conf
/etc/vicartech-local-test/php-fpm.d/
  <service>.conf               # configuration FPM dédiée; www.conf reste intact
```

Les huit comptes et groupes Linux dédiés utilisent le préfixe `vct-local-test-`; leur longueur varie de 19 à 28 caractères, sous la limite Linux de 32. Si les anciens comptes `auth` ou `clients` existent, `install-php-pools.sh` les renomme en place en conservant leur UID/GID; il ne supprime aucun compte. Il ne remplace une ancienne configuration de pool que si son contenu correspond exactement au modèle LOCAL-TEST précédent, et en conserve une copie `.pre-vct-account-migration`. Les bases et comptes MariaDB conservent le préfixe `vicartech_local_test_` : `vicartech_local_test_auth`, `vicartech_local_test_clients`, `vicartech_local_test_appointments`, `vicartech_local_test_interventions`, `vicartech_local_test_inventory`, `vicartech_local_test_billing`, `vicartech_local_test_accounting` et `vicartech_local_test_company`. Chaque compte SQL reçoit des droits uniquement sur sa base. Les secrets, certificats privés, dumps, rapports Playwright et données de compte restent hors Git.

## Nginx et PHP-FPM

`nginx/nginx.conf` est une configuration autonome pour `nginx -c`; elle ne lit pas les sites par défaut. La Gateway est l'hôte TLS `vicartech-local.localhost` sur `127.0.0.1:8444`. Les huit hôtes internes utilisent le même socket d'écoute avec SNI distinct (`auth-service.internal`, `clients-service.internal`, etc.), des certificats signés par la CA locale et mTLS obligatoire. Une entrée `/etc/hosts` locale résout ces noms vers `127.0.0.1`. Le script de configuration reprend les restrictions interservices des fichiers Nginx/Apache versionnés.

Le template `php-fpm/pool.conf.template` génère huit pools et sockets séparés dans une instance FPM dédiée (`vicartech-local-test-php-fpm.service`) qui utilise son propre fichier global de configuration. La préparation des pools ne lance pas leur validation finale, car leurs directives `chdir` ciblent les applications de la première release activée. Après l'activation de cette release et de ses huit liens `apps/`, valider les pools :

```bash
sudo bash infrastructure/local-test/scripts/validate-php-pools.sh
sudo systemctl enable --now vicartech-local-test-php-fpm.service
```

La configuration Nginx doit passer `sudo nginx -t -c /etc/vicartech-local-test/nginx.conf` avant activation ou rechargement de son unité dédiée. Démarrer avec `sudo systemctl enable --now vicartech-local-test-nginx.service`; ne pas démarrer `nginx.service`.

## Ordre des scripts administrateur préparés

Pour reprendre l'installation partielle, vérifier d'abord les identités existantes en lecture seule, puis relancer le script PHP-FPM. Il vérifie les huit identités et les huit fichiers de pool avant de modifier l'état, renomme les anciens comptes reconnus sans changer leurs UID/GID et sauvegarde les modèles de pool précédents au lieu de supprimer les fichiers. S'il rencontre un nom ou un fichier non conforme, il s'arrête et le préserve.

```bash
for service_name in auth clients appointments interventions inventory billing accounting company; do
  getent passwd "vicartech-local-test-$service_name" || true
  getent group "vicartech-local-test-$service_name" || true
  getent passwd "vct-local-test-$service_name" || true
  getent group "vct-local-test-$service_name" || true
done
sudo bash infrastructure/local-test/scripts/install-php-pools.sh
```

Le script prépare les identités, les répertoires de stockage et les configurations des pools sans lancer `php-fpm8.3 -t`. Cette validation est reportée après l'activation de la première release, qui crée les huit chemins `apps/<service>` requis par `chdir`.

Après réussite, reprendre seulement les étapes non encore réalisées : création des bases, génération des certificats et environnements privés, compilation React puis préparation de la release. Installer ensuite la configuration Nginx (elle requiert le répertoire `apps/` et la PKI, mais pas encore les liens applicatifs), activer la release, puis valider les pools PHP-FPM. Cette séquence évite la dépendance circulaire : le changement de release requiert la configuration Nginx, tandis que Nginx n'exige que le répertoire parent `apps/` avant le basculement.

Depuis un état historique où sept comptes, pools et répertoires ont été installés avant l'échec sur `chdir`, relancez le provisionneur idempotent : il ajoute CompanyService et préserve les identités existantes. L'ancien script s'est arrêté avant `systemctl daemon-reload`; reprendre ainsi. Les commandes de création des bases, de PKI et d'environnements sont à omettre si leur étape est déjà complète; leurs scripts refusent de remplacer un état partiel ou des secrets existants.

```bash
# Charger l'unité dédiée déjà installée; cela ne démarre aucun service.
sudo systemctl daemon-reload

# Exécuter seulement si les étapes correspondantes ne sont pas déjà terminées.
sudo bash infrastructure/local-test/scripts/create-local-databases.sh
sudo bash infrastructure/local-test/scripts/generate-local-pki.sh
sudo python3 infrastructure/local-test/scripts/prepare-service-envs.py

# Compiler React sans privilèges.
(cd ../garagetech-frontend && npm run build)

# Préparer une release immuable à partir des deux dépôts officiels.
sudo bash infrastructure/local-test/scripts/build-local-release.sh \
  --backend-root /home/vitalie/Projects/garagetech-backend \
  --frontend-build /home/vitalie/Projects/garagetech-frontend/dist

# Installer et vérifier Nginx pendant que apps/ existe, avant le premier basculement.
sudo bash infrastructure/local-test/scripts/install-configs.sh

# Remplacer RELEASE_SHA256 par l'identifiant imprimé par build-local-release.sh.
sudo bash infrastructure/local-test/scripts/switch-local-release.sh \
  --release-id RELEASE_SHA256
sudo bash infrastructure/local-test/scripts/switch-local-release.sh \
  --release-id RELEASE_SHA256 --apply --confirm-release-id RELEASE_SHA256

# Les chemins apps/<service> existent maintenant; faire la validation FPM finale.
sudo bash infrastructure/local-test/scripts/validate-php-pools.sh
sudo systemctl enable --now vicartech-local-test-php-fpm.service
sudo systemctl enable --now vicartech-local-test-nginx.service
```

Ne pas lancer `nginx.service`; seul `vicartech-local-test-nginx.service` sert LOCAL-TEST. Le script de bascule crée les huit liens `apps/` et `current` avant que `validate-php-pools.sh` teste la configuration. Le contrôle Nginx peut précéder la release : son analyse syntaxique ne requiert pas encore que les racines applicatives existent.

Pour une installation initiale sans état LOCAL-TEST préexistant, l'ordre des scripts est :

```bash
sudo bash infrastructure/local-test/scripts/install-nginx-safe.sh
sudo bash infrastructure/local-test/scripts/install-php-pools.sh
sudo bash infrastructure/local-test/scripts/create-local-databases.sh
sudo bash infrastructure/local-test/scripts/generate-local-pki.sh
sudo python3 infrastructure/local-test/scripts/prepare-service-envs.py
```

Les scripts ajoutent une unité PHP-FPM distincte et une unité Nginx distincte. Ils ne démarrent pas Nginx et ne rechargent pas l'unité PHP-FPM standard. L'activation des unités locales suit l'ordre validé ci-dessus : pool FPM validé, FPM local, puis Nginx local.

Après création des bases et de l'identité age, les commandes de sauvegarde et de répétition de restauration isolée sont :

```bash
sudo bash infrastructure/local-test/scripts/backup-local.sh
sudo bash infrastructure/local-test/scripts/restore-rehearsal-local.sh /srv/garagetech-local-test/backups/NOM_DU_BACKUP.tar.gz.age
```

La répétition restaure exactement les sept ou huit dumps validés (noms de bases historiques ou actuels) dans de nouvelles bases nommées `vicartech_local_test_restore_*` et les documents dans un nouveau répertoire `restore-rehearsals/`; elle ne remplace jamais les bases actives. Elle doit être exécutée après les migrations initiales, lorsque les bases de test contiennent leurs tables.

## Déploiement, sauvegarde et rollback

Chaque release locale est immuable et identifiée par l'empreinte de son artefact (le SHA Git seul n'inclut pas les changements locaux non commités). Les scripts de préparation et d'activation valident les dépendances, conservent le lien précédent puis basculent `current` et les huit liens applicatifs de façon contrôlée. Les migrations SQL restent une étape distincte : sauvegarde chiffrée vérifiée, revue des migrations additives et confirmation humaine avant écriture. Aucun script LOCAL-TEST ne doit contenir d'alias SSH Oracle ni de logique Production.

Les sauvegardes complètes incluent les huit bases préfixées `vicartech_local_test_`, le stockage persistant LOCAL-TEST et `/etc/vicartech-local-test`. La restauration exige une cible LOCAL-TEST vide et isolée; elle ne cible jamais les bases actives. Le rollback applicatif rétablit les liens de code et relance les contrôles HTTP; il ne restaure jamais automatiquement une base.

Les scripts de déploiement et de récupération doivent rester sans `migrate:fresh`, `db:wipe`, `TRUNCATE`, `chmod 777`, arrêt Apache, `docker compose down` ou suppression de volume.

## Validation fonctionnelle

La validation E2E est bloquée jusqu'à ce que Nginx, les huit pools, les huit bases, la Gateway, les certificats mTLS et le vrai build React soient opérationnels. La suite Playwright de livraison doit alors vérifier le document et les assets, les routes SPA directes, CSRF 204, connexion, persistance après actualisation, clients/véhicules/rendez-vous, déconnexion et refus des accès anonymes avec des données synthétiques dédiées. L'exécution ne doit pas utiliser de réponses API simulées.

Ne pas déclarer LOCAL-TEST terminé avec les seuls contrôles de syntaxe ou de santé. Les scénarios non implémentés ou impossibles à exécuter doivent rester explicitement signalés.

## Commandes administrateur requises

Les commandes suivantes nécessitent `sudo` et seront fournies/exécutées manuellement par l'opérateur : installation Nginx; création d'utilisateurs/groupes; création des répertoires sous `/srv` et `/etc`; génération/installation de certificats et secrets; ajout des huit pools; création des bases et comptes SQL; installation de l'unité systemd locale; activation/rechargement Nginx/FPM; déploiement local; dumps/restauration; et vérification des services/listeners. Les scripts doivent refuser de s'exécuter sans UID 0 et vérifier leur cible LOCAL-TEST avant toute écriture.
