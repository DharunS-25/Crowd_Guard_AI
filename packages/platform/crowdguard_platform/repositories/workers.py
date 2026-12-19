"""Owner-scoped worker liveness without publishing internal worker IDs."""
import time


class WorkerStatusRepository:
    def __init__(self, database):
        self.database = database

    def report(self, owner_id, worker_id, *, validation_ready, analysis_ready):
        with self.database.transaction() as connection:
            connection.execute('INSERT OR REPLACE INTO worker_status VALUES (?, ?, ?, ?, ?)',
                               (owner_id, worker_id, time.time(), validation_ready, analysis_ready))

    def status(self, owner_id):
        with self.database.connect() as connection:
            rows = connection.execute('SELECT * FROM worker_status WHERE owner_id=?', (owner_id,)).fetchall()
        fresh = [row for row in rows if time.time() - row['heartbeat_at'] < 20]
        return dict(online=bool(fresh), validation_ready=any(row['validation_ready'] for row in fresh),
                    analysis_ready=any(row['analysis_ready'] for row in fresh))
