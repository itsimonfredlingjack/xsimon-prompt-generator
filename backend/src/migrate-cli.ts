import { openDatabase, migrate, seedLocalProfile, closeDb } from "./db.ts";
import { databasePath } from "./paths.ts";

const db = openDatabase();
const n = migrate(db);
seedLocalProfile(db);
console.log(`Migrations applied: ${n}`);
console.log(`Database: ${databasePath()}`);
db.close();
