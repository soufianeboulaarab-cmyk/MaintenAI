export type CheckDatabase = () => Promise<unknown>;

export async function databaseIsReady(checkDatabase: CheckDatabase) {
  try {
    await checkDatabase();
    return true;
  } catch {
    return false;
  }
}
