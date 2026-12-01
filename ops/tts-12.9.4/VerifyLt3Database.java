import java.sql.Connection;
import org.flywaydb.core.Flyway;
import org.postgresql.ds.PGSimpleDataSource;
import org.tailormap.api.configuration.TtsStartPositionMigrations;

public class VerifyLt3Database {
  private static String value(Connection connection, String sql) throws Exception {
    try (var statement = connection.createStatement(); var rows = statement.executeQuery(sql)) {
      if (!rows.next()) throw new IllegalStateException("Missing verification result");
      return rows.getString(1);
    }
  }

  private static void require(boolean valid, String message) {
    if (!valid) throw new IllegalStateException(message);
  }

  public static void main(String[] args) throws Exception {
    String database = System.getenv("TTS_PROBE_DATABASE");
    require(database != null && database.matches("tts_1294_(dev|replica)_[0-9a-f]{12}"), "Only a temporary LT3 database may be migrated");
    boolean dev = database.startsWith("tts_1294_dev_");
    var source = new PGSimpleDataSource();
    source.setServerNames(new String[]{"127.0.0.1"});
    source.setPortNumbers(new int[]{5432});
    source.setDatabaseName(database);
    source.setUser(System.getenv("TTS_PROBE_USER"));
    source.setPassword(System.getenv("TTS_PROBE_PASSWORD"));

    String history = "SELECT coalesce(jsonb_agg(to_jsonb(h) ORDER BY installed_rank)::text,'[]') FROM %s.flyway_schema_history h";
    String officialHistory = history.formatted("public");
    String privateHistory = history.formatted("tts_start");
    String applications = "SELECT md5(coalesce(jsonb_agg(jsonb_build_array(id,components) ORDER BY id)::text,'[]')) FROM public.application";
    String forms = "SELECT md5(coalesce(jsonb_agg(to_jsonb(f) ORDER BY id)::text,'[]')) FROM public.form f";
    String preferences = "SELECT md5(coalesce(jsonb_agg(to_jsonb(p) ORDER BY application_id, username)::text,'[]')) FROM tts_start.user_start_position p";
    String initialHistory, initialPrivate = null, initialPreferences = null, appHash, formState;
    int version;
    try (var connection = source.getConnection()) {
      require(database.equals(value(connection, "SELECT current_database()")), "Wrong database");
      require("5432:false".equals(value(connection, "SELECT current_setting('port') || ':' || pg_is_in_recovery()::text")), "Wrong PostgreSQL instance");
      version = Integer.parseInt(value(connection, "SELECT max(version::integer) FROM public.flyway_schema_history WHERE version ~ '^[0-9]+$' AND success"));
      require(dev ? version == 40 : version == 37 || version == 38 || version == 40, "Unexpected source migration history");
      initialHistory = value(connection, officialHistory);
      appHash = value(connection, applications);
      formState = value(connection, dev ? forms : "SELECT count(*) FROM public.form");
      if ("true".equals(value(connection, "SELECT (to_regclass('tts_start.flyway_schema_history') IS NOT NULL)::text"))) {
        initialPrivate = value(connection, privateHistory);
        initialPreferences = value(connection, preferences);
      }
      require(!dev || initialPrivate != null, "Missing existing DEV start-position history");
    }

    var flyway = Flyway.configure().dataSource(source).locations("classpath:db/migration")
        .defaultSchema("public").schemas("public", "quartz", "data", "history")
        .cleanDisabled(true).baselineOnMigrate(false).load();
    require(flyway.migrate().migrationsExecuted == 40 - version, "Unexpected number of official migrations");
    require(TtsStartPositionMigrations.migrate(source).migrationsExecuted == (initialPrivate == null ? 1 : 0), "Unexpected start-position migration count");
    flyway.validate();
    require(flyway.migrate().migrationsExecuted == 0, "Official migrations must be repeatable without changes");
    require(TtsStartPositionMigrations.migrate(source).migrationsExecuted == 0, "Start-position migrations must be repeatable without changes");

    try (var connection = source.getConnection()) {
      if (dev) require(initialHistory.equals(value(connection, officialHistory)), "Existing DEV migration history changed");
      require("3".equals(value(connection, "SELECT count(*) FROM public.flyway_schema_history WHERE version IN ('38','39','40') AND success")), "Official V38–V40 missing");
      require("1".equals(value(connection, "SELECT count(*) FROM tts_start.flyway_schema_history WHERE version='1' AND checksum=1761125400 AND success")), "Unexpected start-position V1 checksum");
      require(appHash.equals(value(connection, applications)), "Application components or alert rules changed");
      require(formState.equals(value(connection, dev ? forms : "SELECT count(*) FROM public.form")), "Existing forms changed or were lost");
      if (initialPrivate != null) {
        require(initialPrivate.equals(value(connection, privateHistory)), "Existing start-position history changed");
        require(initialPreferences.equals(value(connection, preferences)), "Existing start positions changed");
      }
    }
    System.out.println("FLYWAY_OK " + (dev ? "DEV" : "REPLICA") + " V" + version + " -> V40, tts_start V1");
  }
}
