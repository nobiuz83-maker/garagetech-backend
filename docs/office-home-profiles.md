# Profils OFFICE et HOME

Cette préparation ne démarre aucun conteneur et ne change ni VirtualBox, ni le réseau CGI, ni les environnements A/B. Les deux profils utilisent `compose.yaml`, la superposition HTTPS `lan.compose.yaml` et la même Gateway `gateway/lan.conf`. Le script `infrastructure/profiles/run-profile.sh` sélectionne explicitement le profil et contrôle le projet, le volume, les réseaux et les ports avant tout démarrage.

| Paramètre | OFFICE | HOME |
| --- | --- | --- |
| Rôle | Développement avec données synthétiques | Exploitation au garage avec données réelles |
| Projet Compose | `vicartech-office` | `vicartech-home` |
| Volume MariaDB persistant | `vicartech_office_database_data` | `vicartech_home_database_data` |
| HTTPS publié | `127.0.0.1:8443` uniquement | IP LAN réservée de la VM, port `443` |
| Origine prévue | `https://localhost:8443` | `https://<nom DNS local>` |
| Certificats, secrets, build React | Répertoires OFFICE distincts | Répertoires HOME distincts |
| Réseau VirtualBox | NAT conservé | Pont à configurer manuellement si compatible |

Les sept services Laravel et MariaDB restent sur le réseau Docker `internal: true`; seul le port HTTPS de la Gateway est publié. Aucun transfert de données entre profils n'est automatisé. Les deux volumes persistent après `stop`. Ne jamais utiliser `down --volumes` pour ces profils.

## Fichiers privés à préparer

Copier `infrastructure/profiles/office.env.example` vers `/etc/vicartech/profiles/office.env` et `home.env.example` vers `/etc/vicartech/profiles/home.env`. Donner le mode `0600` aux deux fichiers. Remplacer tous les chemins `/absolute/...` par des chemins privés **différents**. Les trois variables `STAGE1_SECRETS_DIR`, `AUTH_STAGE2A_SECRETS_DIR` et `AUTH_STAGE2B_SECRETS_DIR` existent seulement parce que le fichier Compose commun les exige à l'interpolation; elles doivent pointer sur le répertoire du profil. La superposition remplace les 28 références de secrets par `PROFILE_SECRETS_DIR`. Ne copier aucun certificat ou mot de passe synthétique dans HOME.

Pour OFFICE, fournir un certificat serveur valide pour `localhost`, signé par une autorité locale de développement reconnue par Firefox dans Ubuntu. Pour HOME, signer un certificat pour le vrai nom DNS local (SAN DNS) ou pour l'IP réservée (SAN IP), avec une nouvelle autorité locale de confiance. La clé privée de cette autorité reste hors Git et hors des appareils clients. Les fichiers de certificat de la Gateway sont `PROFILE_TLS_DIR/server.crt` et `server.key`. Le backend garde ses certificats mTLS propres au profil.

Les services métier Inventory, Interventions, Billing et Accounting exigent Auth v2 et des configurations d'appels croisés HTTPS qui ne figurent pas encore dans `compose.yaml`. Le script refuse `up` jusqu'à ce qu'une configuration additionnelle, ses secrets et ses tests soient prêts et que l'opérateur définisse explicitement `VICARTECH_WORKFLOW_SECURITY_READY=YES`. Cette variable est un verrou d'exploitation, pas une preuve de sécurité. HOME exige en outre `VICARTECH_HOME_ACTIVATION_APPROVED=YES` **après autorisation de l'utilisateur**. Aucun des deux verrous n'est défini ici.

## Build React distinct

Le dossier `dist` actuel peut contenir des valeurs de `.env.local`; ne le monter dans aucun profil. Compiler séparément après avoir choisi l'UUID d'entreprise du profil :

```bash
cd /home/vitalie/Projects/garagetech-frontend
VITE_API_BASE_URL='' VITE_CLIENT_DATA_SOURCE=api VITE_APPOINTMENT_DATA_SOURCE=api \
  VITE_WORKFLOW_API=true VITE_WORKFLOW_COMPANY_ID='<UUID-entreprise-office>' \
  npm run build -- --outDir dist-office
```

Pour HOME, utiliser l'UUID de son entreprise et `--outDir dist-home`, seulement lorsque l'environnement réel a été autorisé. Définir `PROFILE_FRONTEND_DIST` vers le dossier correspondant. Le code appelle les API par URL relative depuis l'origine HTTPS de la Gateway. Les écrans qui demeurent locaux affichent un avertissement de non-synchronisation.

## Commandes

Depuis `/home/vitalie/Projects/garagetech-backend` :

```bash
# Validation sans démarrage
infrastructure/profiles/run-profile.sh office config
infrastructure/profiles/run-profile.sh home config

# OFFICE, après provisionnement des secrets et de la sécurité du workflow
VICARTECH_WORKFLOW_SECURITY_READY=YES infrastructure/profiles/run-profile.sh office up
infrastructure/profiles/run-profile.sh office down

# HOME, seulement après approbation, configuration manuelle du réseau et validation
VICARTECH_WORKFLOW_SECURITY_READY=YES VICARTECH_HOME_ACTIVATION_APPROVED=YES \
  infrastructure/profiles/run-profile.sh home up
infrastructure/profiles/run-profile.sh home down
```

`down` arrête les conteneurs sans supprimer les volumes. Le profil OFFICE existant de développement dans Firefox peut continuer à être utilisé sur la VM en NAT sans exécuter cette nouvelle pile. Sa validation antérieure n'est pas une validation de ce profil Compose neuf.

## Étapes manuelles HOME

1. À domicile, vérifier que le pont VirtualBox fonctionne avec la carte physique et le routeur; relever l'IP effective de la VM. Réserver son adresse DHCP par MAC dans le routeur. Remplir `PROFILE_BIND_IP` avec cette IP; ne pas copier `10.0.2.15` de NAT.
2. Créer un nom DNS local résolu par Windows, Android et la tablette, puis remplir `PROFILE_HOST`, `PROFILE_ORIGIN` et `PROFILE_STATEFUL_DOMAIN` avec l’origine exacte du navigateur (port inclus seulement s’il n’est pas standard). Le certificat serveur doit contenir exactement ce nom. Installer seulement le certificat public de l'autorité sur chaque appareil et vérifier le cadenas sans exception TLS.
3. Autoriser TCP 443 vers la VM depuis le LAN du garage seulement; ne publier aucun autre port Docker, ne configurer aucune redirection Internet. Toute modification du pare-feu hôte Windows ou de VirtualBox demande une autorisation préalable.
4. Créer les bases et comptes SQL HOME dans son volume propre, les secrets nouveaux, l'administrateur et l'entreprise réelle. Configurer Auth v2 et les appels croisés sécurisés, puis valider connexion, CSRF, parcours métier, partage entre deux navigateurs, redémarrage et sauvegarde/restauration isolée. Aucun import historique n'est automatique.

## Résultats de préparation

Les deux configurations Compose ont été analysées sans démarrage avec des valeurs d'exemple; la validation contrôle les neuf conteneurs (Gateway, MariaDB, sept services), leurs réseaux internes, l'unique port publié, et les deux noms de volumes distincts. La syntaxe Nginx HTTPS avait été validée dans un conteneur hors réseau avec certificat jetable. Le mécanisme de sauvegarde a été restauré sur sept bases fictives isolées lors de la préparation précédente. Aucun essai réseau HOME, aucun nouveau parcours Firefox OFFICE et aucun appareil Windows/Android n'ont été validés dans cette étape.
