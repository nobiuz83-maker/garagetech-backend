# LOT 0 — Rapport de validation documentaire

## Périmètre

Validation hors ligne des documents et contrats de conception uniquement. Aucune API v2 n’est implémentée ou activée par ce lot. Aucun test applicatif, accès aux données, commande Docker ou modification des environnements A/B n’a été effectué. Les deux clients et six véhicules archivés restent inchangés. Aucun commit ou push.

## Contrôles réussis

- Lecture JSON des cinq documents JSON du lot ; contrôle des clés dupliquées.
- Résolution des références JSON locales et entre fichiers, y compris le schéma externe des événements.
- Cohérence des propriétés obligatoires avec les propriétés déclarées des objets.
- Unicité des operationId et correspondance des paramètres de chemin avec les segments des routes.
- Attribution des opérations à l’une des sept applications Laravel.
- Référencement des permissions d’API dans le catalogue ; cohérence des permissions et prérequis des sept rôles proposés.
- Présence conjointe de session et CSRF sur les écritures publiques ; présence de leur clé d’idempotence.
- Résolution des liens relatifs des documents Markdown du lot avant ajout du présent rapport.

Résultats : 104 chemins et 152 opérations publiques cibles ; 16 chemins et 17 opérations internes cibles ; 65 permissions et sept rôles proposés. Aucun échec sur ces contrôles après résolution correcte des chemins de référence relatifs par le vérificateur.

## Limites et suites

Ces contrôles structurels Python standard ne constituent pas une validation normative complète OpenAPI 3.1 / JSON Schema. Aucun validateur spécialisé n’a été installé. La revue du contrat et sa validation normative restent une porte d’acceptation avant génération de clients ou implémentation.

Les tests Laravel, React, MariaDB, mTLS et Docker ne sont pas exécutés dans ce lot documentaire. Les scénarios à développer sont décrits dans [Transition et acceptation](lot-0-transition-and-acceptance.md). Aucune conclusion sur leur réussite à l’exécution n’est déduite des documents.

Les contrats donnent le socle cible et les invariants ; les variantes détaillées de certains domaines restent à compléter avant leur lot. La [matrice de parité React](lot-0-react-contract-mapping.md) interdit de remplacer un écran ou repository dont les champs et workflows existants ne sont pas couverts. Aucun basculement n’est autorisé par ce rapport.

Les décisions métier ouvertes figurent dans [l’index d’architecture](lot-0-architecture.md). L’affectation réelle des données aux entreprises, les rôles initiaux et le démarrage du lot 1 nécessitent une validation explicite distincte.
