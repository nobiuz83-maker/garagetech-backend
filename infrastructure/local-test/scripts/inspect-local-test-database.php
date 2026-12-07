<?php

declare(strict_types=1);

use Illuminate\Contracts\Console\Kernel;
use Illuminate\Support\Facades\DB;

$serviceNames = ['auth', 'clients', 'appointments', 'interventions', 'inventory', 'billing', 'accounting', 'company'];
$requiredTablesByService = [
    'auth' => ['users', 'sessions'],
    'clients' => ['owner_subjects', 'clients', 'vehicles'],
    'appointments' => ['owner_subjects', 'client_vehicle_associations', 'appointments', 'appointment_schedules'],
    'interventions' => ['company_subjects', 'interventions', 'intervention_idempotency_keys'],
    'inventory' => ['company_subjects', 'inventory_products', 'inventory_movements', 'inventory_intervention_lines'],
    'billing' => ['company_subjects', 'billing_invoices', 'billing_payments', 'company_commercial_settings'],
    'accounting' => ['company_subjects', 'company_security_policies', 'company_security_audits'],
    'company' => ['companies', 'company_creation_requests', 'company_memberships', 'company_membership_roles', 'company_permission_grants', 'company_security_nonces', 'company_security_audits'],
];

$arguments = array_slice($argv, 1);
if (count($arguments) !== 3 || ! in_array($arguments[0], $serviceNames, true)
    || ! in_array($arguments[2], ['preflight', 'schema', 'empty'], true)) {
    fwrite(STDERR, "Usage: php inspect-local-test-database.php SERVICE APP_PATH preflight|schema|empty\n");
    exit(2);
}

[$serviceName, $applicationPath, $mode] = $arguments;
$applicationRoot = '/srv/garagetech-local-test';
$expectedApplicationPath = realpath("$applicationRoot/apps/$serviceName");
$resolvedApplicationPath = realpath($applicationPath);
$currentReleasePath = realpath("$applicationRoot/current");
$expectedDatabase = "vicartech_local_test_$serviceName";

if ($expectedApplicationPath === false || $resolvedApplicationPath === false
    || $resolvedApplicationPath !== $expectedApplicationPath
    || $currentReleasePath === false
    || ! str_starts_with($resolvedApplicationPath, "$currentReleasePath/services/")) {
    fwrite(STDERR, "The requested service is not part of the active LOCAL-TEST release.\n");
    exit(1);
}

if (! is_file("$resolvedApplicationPath/artisan") || ! is_file("$resolvedApplicationPath/vendor/autoload.php")) {
    fwrite(STDERR, "The active LOCAL-TEST Laravel application is incomplete.\n");
    exit(1);
}

require "$resolvedApplicationPath/vendor/autoload.php";
$application = require "$resolvedApplicationPath/bootstrap/app.php";
$application->make(Kernel::class)->bootstrap();

$connectionName = config('database.default');
$connectionConfiguration = config("database.connections.$connectionName");
if (! is_array($connectionConfiguration)
    || $connectionName !== 'mysql'
    || ($connectionConfiguration['driver'] ?? null) !== 'mysql'
    || ($connectionConfiguration['host'] ?? null) !== '127.0.0.1'
    || (string) ($connectionConfiguration['port'] ?? '') !== '3306'
    || ($connectionConfiguration['database'] ?? null) !== $expectedDatabase
    || ($connectionConfiguration['username'] ?? null) !== $expectedDatabase) {
    fwrite(STDERR, "Laravel's effective LOCAL-TEST database configuration is outside the expected isolated target.\n");
    exit(1);
}

try {
    $databaseConnection = DB::connection($connectionName);
    $databaseIdentity = $databaseConnection->selectOne(
        'SELECT DATABASE() AS database_name, CURRENT_USER() AS authenticated_account, @@port AS server_port'
    );
} catch (Throwable $exception) {
    fwrite(STDERR, "The configured LOCAL-TEST database connection failed.\n");
    exit(1);
}

if ($databaseIdentity->database_name !== $expectedDatabase
    || $databaseIdentity->authenticated_account !== "$expectedDatabase@127.0.0.1"
    || (string) $databaseIdentity->server_port !== '3306') {
    fwrite(STDERR, "MariaDB's effective database, account host, or port does not match LOCAL-TEST.\n");
    exit(1);
}

$tableRows = $databaseConnection->select('SHOW TABLES');
$tableNames = array_map(static fn (object $row): string => (string) array_values((array) $row)[0], $tableRows);
$tableNameSet = array_fill_keys($tableNames, true);
$migrationDirectory = "$resolvedApplicationPath/database/migrations";
$migrationFiles = glob("$migrationDirectory/*.php") ?: [];
if ($migrationFiles === []) {
    fwrite(STDERR, "The active LOCAL-TEST service has no migration files.\n");
    exit(1);
}

if ($mode === 'empty') {
    if ($serviceName !== 'company' || ! isset($tableNameSet['companies'])
        || $databaseConnection->table('companies')->exists()) {
        fwrite(STDERR, "The isolated CompanyService database is not empty.\n");
        exit(1);
    }

    fwrite(STDOUT, "CompanyService schema is initialized with no companies.\n");
    exit(0);
}

if ($mode === 'preflight') {
    if (! isset($tableNameSet['migrations']) && $tableNames !== []) {
        fwrite(STDERR, "The LOCAL-TEST database has tables without Laravel migration history; manual review is required.\n");
        exit(1);
    }
    if (isset($tableNameSet['migrations'])) {
        $appliedMigrations = $databaseConnection->table('migrations')->pluck('migration')->all();
        if ($appliedMigrations === [] && array_diff($tableNames, ['migrations']) !== []) {
            fwrite(STDERR, "The migration history is empty but application tables exist; manual review is required.\n");
            exit(1);
        }
        $knownMigrationNames = array_map(
            static fn (string $migrationFile): string => pathinfo($migrationFile, PATHINFO_FILENAME),
            $migrationFiles
        );
        if (array_diff($appliedMigrations, $knownMigrationNames) !== []) {
            fwrite(STDERR, "The migration history contains unknown entries; no migration was started.\n");
            exit(1);
        }
        if (count(array_unique($appliedMigrations)) !== count($appliedMigrations)) {
            fwrite(STDERR, "The migration history contains duplicate entries; no migration was started.\n");
            exit(1);
        }
    }
    printf("%s database configuration and migration preflight verified.\n", $serviceName);
    exit(0);
}

$missingTables = array_values(array_diff($requiredTablesByService[$serviceName], $tableNames));
if ($missingTables !== []) {
    fwrite(STDERR, "Required LOCAL-TEST tables are missing: ".implode(', ', $missingTables).".\n");
    exit(1);
}

if (! isset($tableNameSet['migrations'])) {
    fwrite(STDERR, "Laravel's migration table is missing.\n");
    exit(1);
}

$appliedMigrations = $databaseConnection->table('migrations')->pluck('migration')->all();
$expectedMigrationNames = array_map(
    static fn (string $migrationFile): string => pathinfo($migrationFile, PATHINFO_FILENAME),
    $migrationFiles
);
$pendingMigrations = array_values(array_diff($expectedMigrationNames, $appliedMigrations));
$unknownMigrations = array_values(array_diff($appliedMigrations, $expectedMigrationNames));
if ($pendingMigrations !== [] || $unknownMigrations !== [] || count($appliedMigrations) !== count($expectedMigrationNames)) {
    fwrite(STDERR, "The applied migration history does not exactly match the active release for this service.\n");
    exit(1);
}

printf("%s database, required tables, and %d migrations verified.\n", $serviceName, count($expectedMigrationNames));
