# Écart exact entre le parcours serveur validé et la préparation LAN

État du 18 novembre 2026. Ce dossier prépare le déploiement; aucune route LAN n'a été démarrée.

| Domaine | React existant | Laravel existant | Gateway LAN préparée | Point restant |
| --- | --- | --- | --- | --- |
| Auth | Cookie, CSRF, connexion | AuthService | `/login`, `/logout`, `/sanctum/csrf-cookie`, `/api/user` | Compte et adhésion à une entreprise réelle, secrets et certificat LAN |
| Clients, véhicules | `VITE_CLIENT_DATA_SOURCE=api`; instantané relu après connexion | ClientsService, MariaDB | `/api/v1/clients`, `/api/v1/vehicles` | Base et compte SQL permanents distincts |
| Rendez-vous | `VITE_APPOINTMENT_DATA_SOURCE=api` | AppointmentsService, MariaDB | `/api/v1/appointments`, `/api/v1/appointment-schedule` | Base et compte SQL permanents distincts |
| Interventions | `VITE_WORKFLOW_API=true`, entreprise UUID, liste et écritures API | InterventionsService, MariaDB | `/api/v1/interventions` ajouté | Activer la sécurité entreprise et ses certificats/secrets privés |
| Produits et pièces consommées | API en mode workflow; écran stock global toujours local | InventoryService, MariaDB | `/api/v1/inventory` ajouté | Contrats sécurisés Inventory ↔ Interventions/Billing et Auth v2 |
| Factures, PDF | API en mode workflow, PDF créé depuis le snapshot SQL | BillingService, MariaDB | `/api/v1/invoices` ajouté | Contrats sécurisés Billing ↔ Interventions/Inventory et Auth v2 |
| Paiements | POST et relecture facture API en mode workflow | BillingService, MariaDB | `/api/v1/invoices/{id}/payments` via route ci-dessus | Même prérequis que Billing |
| Comptabilité, devis, bons de travail, fournisseurs, achats, stock global, paramètres du garage | Stockage navigateur | Services correspondants ou fondations présentes, sans raccordement à ces écrans | Aucun nouveau routage public | Message visible « non synchronisé » en mode local; ne pas supprimer les données |

Les quatre données demandées sont donc servies par MariaDB **lorsque les trois options React et l'entreprise UUID sont configurées**, avec authentification et services opérationnels. Les identifiants des commandes en attente sont gardés temporairement dans localStorage pour l'idempotence, mais les clients, véhicules, interventions, factures et paiements du mode serveur y sont relus via API. La préparation LAN ne prouve pas encore le partage entre deux sessions. Les paramètres de taxe et d'identité du garage utilisés au moment d'émettre une facture restent locaux au navigateur; le snapshot de la facture émise est ensuite enregistré dans Billing.

## Configuration à fournir avant un essai LAN isolé

1. Projet Compose **distinct** des piles A/B et de la pile synthétique, volume MariaDB persistant distinct, sept bases et comptes SQL propres, secrets et certificats internes nouveaux. Les profils OFFICE/HOME de `office-home-profiles.md` isolent projet, volume, secrets, build React et port. Le fichier Compose commun exige encore les variables `STAGE1_*` à l’interpolation; la superposition les remplace par les secrets du profil. Auth v2 et les appels croisés sécurisés des quatre services métier restent à configurer avant tout démarrage de la nouvelle pile.
2. Auth : `APP_URL` et `FRONTEND_URL=https://vicartech.garage.home`, `SANCTUM_STATEFUL_DOMAINS=vicartech.garage.home`, cookie `Secure`, certificat LAN signé pour le vrai nom. Vérifier les proxys de confiance Laravel et les réponses CSRF sous HTTPS.
3. Quatre services métier : `COMPANY_SECURITY_ENABLED=true`, `AUTH_SERVICE_V2_URL`, fichiers CA/certificat/clé/signature propres à chacun, clés de vérification côté Auth, politiques et adhésion de l'entreprise. Les appels croisés Billing, Inventory et Interventions demandent leurs URL HTTPS internes, certificats et clés de signature. Les valeurs requises sont définies dans `config/company_security.php`, `config/billing_references.php` et `config/inventory_references.php` des services. Ne pas remplacer ces contrôles par HTTP non vérifié entre services ni désactiver TLS.
4. Build React isolé : `VITE_API_BASE_URL=''`, `VITE_CLIENT_DATA_SOURCE=api`, `VITE_APPOINTMENT_DATA_SOURCE=api`, `VITE_WORKFLOW_API=true`, `VITE_WORKFLOW_COMPANY_ID=<UUID réel créé dans Auth>`. Ces variables sont figées au build; ne pas réutiliser le `dist` généré avec `.env.local` ou des identifiants synthétiques.
5. Réserver l'IP DHCP de la VM et le DNS local; configurer VirtualBox en pont et le pare-feu Ubuntu après autorisation. Seul TCP 443 de la Gateway doit être accessible depuis le LAN. Aucun port de MariaDB ou des services ne doit être publié.

## Test de partage à exécuter sur une installation isolée

Créer une entreprise et deux comptes de test autorisés dans **une nouvelle base isolée**. Dans le navigateur A, se connecter, créer un client, son véhicule, une intervention, émettre le PDF de facture et enregistrer un paiement. Noter les UUID, le numéro de facture, le montant et le solde. Ouvrir le navigateur B dans un profil neuf et sans copier localStorage ni IndexedDB; se connecter à la même entreprise. Rechercher le même client et véhicule, ouvrir l'intervention, la facture et ses paiements; comparer les UUID et montants. Actualiser les deux navigateurs, puis redémarrer l'instance isolée et vérifier de nouveau. Vérifier en parallèle que la table SQL correspondant à chaque UUID contient la donnée et qu'aucun port interne n'est joignable depuis un autre appareil. Consigner séparément Firefox, Windows et Android; aucun de ces appareils n'est validé par ce document.

## Sauvegarde

Le script `infrastructure/lan/backup-databases.sh` refuse par défaut un dossier non monté, exige un fichier de mot de passe régulier en mode 0600, écrit une archive en mode 0600 dans un dossier 0700, vérifie gzip et conserve 30 jours. Le test isolé du 18 novembre a créé sept bases fictives dans un nouveau conteneur MariaDB 10.6, exécuté le script, restauré l'archive dans un second nouveau conteneur et relu les sept marqueurs. Succès. Ce test vérifie le mécanisme, **pas** la restauration d'une vraie sauvegarde ViCarTech complète avec toutes ses migrations et données. La destination permanente, l'utilisateur SQL de sauvegarde, la supervision du timer et une restauration d'une vraie archive restent à valider avant activation.
