# ViCarTech OFFICE sur Ubuntu

OFFICE est la pile synthétique locale `vicartech-lot1-integration-office`. Sa configuration, ses certificats, ses comptes et ses sauvegardes résident dans `garagetech-backend/.private/office/`, hors Git. Ses sept volumes MariaDB appartiennent exclusivement à ce projet Docker. Les anciens volumes synthétiques, les environnements A/B et HOME ne sont pas utilisés.

## Utilisation quotidienne

Depuis `~/Projects/garagetech-backend` :

```bash
infrastructure/profiles/office.sh start
infrastructure/profiles/office.sh status
firefox --no-remote --profile "$HOME/snap/firefox/common/.mozilla/firefox/vicartech-office" https://localhost:8443/
infrastructure/profiles/office.sh stop
```

`stop` arrête les conteneurs sans supprimer ni leurs volumes ni leur configuration. La seule entrée publiée est `127.0.0.1:8443`. Le certificat de `localhost` est signé par l'autorité OFFICE. Sa partie publique est `.private/office/authority/cert.pem`; elle est déjà approuvée dans le profil Firefox dédié indiqué ci-dessus. Ce profil distinct évite de modifier les paramètres du profil Firefox personnel. Ne désactivez jamais la vérification TLS. Les clés privées de l'autorité restent dans `.private/office/` et ne doivent pas être copiées dans un navigateur.

Connectez-vous avec le compte synthétique `owner-a@example.invalid`. Le mot de passe généré est conservé dans `.private/office/accounts.json`, propriété `password` du compte correspondant. Consultez ce fichier localement, sans le publier ni le copier dans des journaux. Les données OFFICE sont fictives et ne doivent pas recevoir de données commerciales réelles.

## Sauvegarde et restauration isolée

La pile doit fonctionner pendant la sauvegarde :

```bash
infrastructure/profiles/office.sh backup
python3 infrastructure/profiles/restore-office-isolated.py .private/office/backups/NOM_DU_DOSSIER
```

La sauvegarde couvre les sept bases MariaDB, inclut des sommes SHA-256 et se trouve dans un répertoire privé sous `.private/office/backups/`. La restauration crée un **nouveau** volume et un conteneur MariaDB sans réseau, vérifie les sept bases, puis arrête le conteneur. Elle ne remplace aucune base OFFICE active. Conservez plusieurs sauvegardes et copiez-en régulièrement une sur un support distinct de la VM, avec accès limité.

`infrastructure/profiles/office.sh verify` contrôle la persistance des enregistrements fictifs créés pendant le test initial. Les identifiants de ces enregistrements sont conservés dans `.private/office/smoke-records.json`.

## Limites de la validation

Le parcours HTTPS, connexion Firefox, affichage des données et téléchargement d'une facture PDF ont été vérifiés dans Firefox Ubuntu avec la vérification TLS active. La création client, véhicule, intervention, facture et paiement, puis leur persistance après redémarrage, ont été vérifiées par les API HTTPS avec cookie de session et CSRF. Le parcours complet de création manuelle dans l'interface Firefox reste à vérifier par un utilisateur. Aucune validation Windows, Android ou réseau domestique n'a été effectuée.
