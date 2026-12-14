package com.lmulaptimer

import com.lmulaptimer.data.BackupArchive
import com.lmulaptimer.data.BackupAuto
import com.lmulaptimer.data.BackupCodec
import com.lmulaptimer.data.LapRow
import com.lmulaptimer.data.SessionRow
import com.lmulaptimer.data.SetupRow
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.time.Instant
import java.time.ZoneId

class BackupAutoTest {

    private val session = SessionRow(
        id = "session-1",
        startedAt = 1_700_000_000_000L,
        track = "Circuit de la Sarthe",
        car = "Ferrari 499P",
        carClass = "Hypercar",
        sessionType = "race",
        lapCount = 2,
        bestLapMs = 215_000L,
        synced = true,
        setupId = "setup-1",
    )

    private fun lap(id: String, number: Int) = LapRow(
        id = id,
        sessionId = "session-1",
        track = "Circuit de la Sarthe",
        car = "Ferrari 499P",
        sessionType = "race",
        lapNumber = number,
        lapTimeMs = 215_000L,
        sector1Ms = 70_000L,
        sector2Ms = 72_000L,
        sector3Ms = 73_000L,
        valid = true,
        outLap = false,
        fuelUsedL = 3.12,
        veUsed = 0.031,
        topSpeedKmh = 331.5,
        startedAt = 1_700_000_200_000L,
        airTempC = 21.5,
        trackTempC = 28.0,
    )

    private val setup = SetupRow(
        id = "setup-1",
        track = "Circuit de la Sarthe",
        car = "Ferrari 499P",
        name = "Le Mans Low Drag",
        notes = "Flügel flach",
        updatedAt = 1_700_000_300_000L,
        payload = "Flügel=3\nReifendruck=200",
    )

    private fun tempDir(): File = Files.createTempDirectory("lmu-backup").toFile()

    private fun deleteTree(dir: File) {
        dir.walkBottomUp().forEach { it.delete() }
    }

    private fun emptyZip(): (java.io.OutputStream) -> Unit = { stream ->
        BackupArchive.write(stream, "{\"sessions\":[],\"setups\":[]}", emptyMap())
    }

    @Test
    fun namesAreChronological() {
        val zone = ZoneId.of("Europe/Berlin")
        val older = BackupAuto.fileName(1_700_000_000_000L, zone)
        val newer = BackupAuto.fileName(1_700_000_000_000L + 86_400_000L, zone)
        assertEquals("backup-20231114-2313.zip", older)
        assertTrue(older < newer)
        assertTrue(newer.endsWith(".zip"))
    }

    @Test
    fun listIsNewestFirst() {
        val dir = tempDir()
        try {
            val base = Instant.parse("2026-12-01T08:00:00Z").toEpochMilli()
            val oldest = BackupAuto.write(dir, base, emptyZip())
            val middle = BackupAuto.write(dir, base + 3_600_000L, emptyZip())
            val newest = BackupAuto.write(dir, base + 7_200_000L, emptyZip())

            val names = BackupAuto.list(dir).map { it.name }
            assertEquals(listOf(newest.name, middle.name, oldest.name), names)
        } finally {
            deleteTree(dir)
        }
    }

    @Test
    fun rotationKeepsNewestSevenAndDeletesTheRest() {
        val dir = tempDir()
        try {
            val base = Instant.parse("2026-11-01T06:00:00Z").toEpochMilli()
            val written = (0 until 9).map { day ->
                BackupAuto.write(dir, base + day * 86_400_000L, emptyZip()).name
            }

            val remaining = BackupAuto.list(dir).map { it.name }
            assertEquals(BackupAuto.KEEP, remaining.size)
            assertEquals(written.takeLast(BackupAuto.KEEP).reversed(), remaining)
            assertFalse(File(dir, written.first()).exists())
            assertTrue(File(dir, written.last()).exists())
        } finally {
            deleteTree(dir)
        }
    }

    @Test
    fun verifyCountsSessionsLapsSetupsAndSamples() {
        val dir = tempDir()
        try {
            val metadata = BackupCodec.encode(
                sessions = listOf(session),
                lapsBySession = mapOf(session.id to listOf(lap("lap-1", 1), lap("lap-2", 2))),
                setups = listOf(setup),
            )
            val backup = BackupAuto.write(dir, Instant.parse("2026-12-14T09:00:00Z").toEpochMilli()) { stream ->
                BackupArchive.write(
                    stream,
                    metadata,
                    mapOf("lap-1" to "{\"distance_m\":[0,1]}", "lap-2" to "{\"distance_m\":[0,1]}"),
                )
            }

            val check = BackupAuto.verify(backup.file)
            assertTrue(check.error, check.ok)
            assertEquals(1, check.sessions)
            assertEquals(2, check.laps)
            assertEquals(1, check.setups)
            assertEquals(2, check.samples)
            assertTrue(backup.sizeBytes > 0)
        } finally {
            deleteTree(dir)
        }
    }

    @Test
    fun verifyReportsBrokenCopyInsteadOfCrashing() {
        val dir = tempDir()
        try {
            dir.mkdirs()
            val broken = File(dir, "backup-20261214-1200.zip")
            broken.writeText("kein ZIP")

            val check = BackupAuto.verify(broken)
            assertFalse(check.ok)
            assertTrue(check.error.isNotBlank())
        } finally {
            deleteTree(dir)
        }
    }
}
