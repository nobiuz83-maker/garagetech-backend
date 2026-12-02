# Préparation LAN ViCarTech (non activée)

## État constaté le 18 novembre 2026

La VM consultée n'expose pas ses adresses réseau au processus d'inspection (`ip` : `Operation not permitted`). `VBoxManage` n'est pas disponible ici. L'adresse IP, le mode VirtualBox et la portée du pare-feu restent donc **à vérifier sur la VM et l'hôte**. Aucun appareil Windows ou Android n'a été testé. La pile `compose.yaml` existante utilise un réseau Docker interne et n'expose aucun port. Les sept services Laravel existent, mais la Gateway actuelle ne route que l'authentification, les clients, les véhicules et les rendez-vous. Interventions, inventaire, facturation, paiements et comptabilité n'ont pas encore tous un parcours serveur complet. Des modules React écrivent toujours dans localStorage et des reçus dans IndexedDB. Le parcours métier complet demandé ne doit donc pas être présenté comme multiappareil ou prêt pour production.

## Architecture visée

```text
Windows / Android / tablette -- HTTPS 443 --> Ubuntu VM : Gateway Nginx
                                               |-- React statique
                                               |-- API internes (Docker seulement)
                                               +-- MariaDB (Docker seulement)
```

Utiliser une carte VirtualBox en **accès par pont** sur le réseau de confiance du garage. Réserver dans le DHCP du routeur une adresse fixe pour la MAC de la VM. L'URL prévue est `https://vicartech.garage.home/`, sous réserve que le DNS local du routeur résolve ce nom vers l'adresse réservée. Ce nom et l'adresse sont des propositions, pas des valeurs détectées. Si le routeur ne permet pas de DNS local, choisir l'IP réservée comme URL et inclure une SAN de type IP dans le certificat. Ne pas utiliser un nom `.local` sans vérifier les conflits mDNS. Isoler le Wi-Fi invité du service. N'activer ni redirection de ports du routeur, ni DMZ, ni tunnel public.

Sur l'hôte Windows, vérifier manuellement le mode réseau dans VirtualBox. Sur Ubuntu, relever `ip -br address`, `ip route`, `hostname -I` et `sudo ufw status verbose`. Dans le routeur, réserver la MAC et configurer le DNS local. Vérifier depuis Windows `nslookup vicartech.garage.home` et depuis Android, sur le Wi-Fi du garage, la résolution du même nom. Le pare-feu Ubuntu devra autoriser TCP 443 depuis le sous-réseau du garage seulement. Toute modification de VirtualBox, du réseau Windows ou du pare-feu hôte exige l'autorisation de l'utilisateur.

## TLS et accès

Créer **une nouvelle autorité locale dédiée au LAN**, hors Git, idéalement sur un support hors VM. Conserver la clé de l'autorité hors VM et chiffrée. Générer une clé serveur et un certificat signé avec SAN DNS `vicartech.garage.home` (ou SAN IP de l'adresse choisie), usage `serverAuth`, puis placer seulement `server.crt` et `server.key` dans un répertoire privé de la VM, permissions 0600. Ne pas réutiliser l'autorité interne synthétique des microservices. Distribuer seulement le certificat public de l'autorité.

Installer ce certificat racine sur Windows 11 dans « Autorités de certification racines de confiance » (magasin de l'ordinateur, avec droits administrateur), puis vérifier le cadenas sans exception. Sur Android, importer le certificat CA depuis Paramètres > Sécurité > Chiffrement et identifiants > Installer un certificat > Certificat CA (libellés variables selon version) ; accepter l'avertissement système et vérifier dans le navigateur. Sur Ubuntu, copier le certificat public dans `/usr/local/share/ca-certificates/` et exécuter `sudo update-ca-certificates`. Sur les autres appareils, suivre la procédure du magasin de confiance système/navigateur. Ne jamais importer la clé privée CA. Certains navigateurs ou applications utilisent leur propre magasin : vérifier réellement chacun.

`lan.compose.yaml` est la superposition HTTPS commune des profils OFFICE/HOME : OFFICE lie `127.0.0.1:8443`, HOME lie le port 443 à `PROFILE_BIND_IP`; le frontend statique et les API partagent la même origine et les cookies de session sont sécurisés. Voir `office-home-profiles.md`. Le frontend doit être construit avec `VITE_API_BASE_URL=''`, `VITE_CLIENT_DATA_SOURCE=api`, `VITE_APPOINTMENT_DATA_SOURCE=api` et un nom de société réel seulement lorsque le contrat métier correspondant est prêt. La Gateway existante ne doit pas être lancée sur le LAN tant que les routes des autres modules, les secrets et l'authentification ne sont pas validés. L'API relative conserve CSRF et les cookies avec `credentials: include`. L'en-tête `X-Forwarded-Proto` provient de HTTPS sur la Gateway ; vérifier les proxys de confiance Laravel et le comportement des cookies en test isolé.

## Environnement réel et démarrage futur

Créer un projet Compose distinct et un volume MariaDB distinct des environnements A/B et de la pile synthétique. Générer de nouveaux mots de passe SQL, clés Laravel, clés de signature et certificats internes ; conserver les secrets hors Git avec permissions 0600. Créer les sept bases dans ce volume, appliquer seulement les migrations additives après sauvegarde, créer un administrateur avec une procédure contrôlée et saisir les paramètres réels du garage. Ne pas importer de données historiques ou synthétiques. Ne pas effacer localStorage ou IndexedDB. Le mode serveur de chaque module doit être activé explicitement et vérifié ; les modules encore locaux bloquent l'activation réelle.

Une fois l'ensemble validé et autorisé : construire React, vérifier le certificat, le DNS, les secrets et la sauvegarde, puis démarrer le projet Compose dédié avec la superposition LAN. Ne pas démarrer la pile `compose.yaml` de validation en supposant qu'elle représente l'environnement réel. Prévoir un service systemd Docker/Compose seulement après validation du redémarrage et de la restauration.

## Sauvegarde et restauration

`infrastructure/lan/backup-databases.sh` prépare un dump cohérent quotidien des sept bases et de la base Auth, compressé et vérifié, avec conservation de 30 jours. Installer `mariadb-client`, créer un utilisateur SQL de sauvegarde à privilèges minimaux et monter un disque ou partage séparé de la VM à `/mnt/vicartech-backups`. Configurer `/etc/vicartech/backup.env` et le fichier mot de passe hors Git ; adapter les exemples systemd puis activer le timer uniquement après autorisation. Surveiller les échecs du timer et l'espace disponible. Sauvegarder aussi les éventuels fichiers applicatifs persistants et les secrets chiffrés séparément. Un dump de la VM seule ne remplace pas une copie hors VM.

Pour tester la restauration : créer une VM ou un projet Compose **isolé**, copier une archive de sauvegarde, vérifier `gzip -t`, importer dans une instance MariaDB vide et isolée (`gzip -dc archive.sql.gz | mariadb ...`), contrôler les tables et les comptes, puis exécuter le parcours métier de validation sans accès aux données réelles. Ne jamais restaurer ce dump sur les environnements A/B ou la base réelle. Aucun test de restauration n'a été exécuté ici.

## Validation bloquante

Avant mise en service : vérifier HTTPS depuis Windows puis Android/tablette, connexion, client, véhicule, intervention, facture PDF, paiement, actualisation, comparaison entre deux appareils, redémarrage Ubuntu et persistance. Vérifier aussi qu'aucun port MariaDB ni microservice n'est accessible depuis le LAN et que les sauvegardes se restaurent. Consigner les résultats appareil par appareil. **Aucun de ces tests LAN n'a été exécuté dans cette préparation.**
