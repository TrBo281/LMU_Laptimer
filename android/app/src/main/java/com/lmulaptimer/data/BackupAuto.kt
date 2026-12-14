package com.lmulaptimer.data

import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.OutputStream
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** One daily safety copy in the app's own folder. */
data class BackupFile(
    val file: File,
    val createdAt: Long,
    val sizeBytes: Long,
) {
    val name: String get() = file.name
}

/** Result of reading a safety copy back; touches no database. */
data class BackupCheck(
    val ok: Boolean,
    val sessions: Int = 0,
    val laps: Int = 0,
    val setups: Int = 0,
    val samples: Int = 0,
    val error: String = "",
)

/**
 * Daily ZIP safety copies of the archive in `filesDir/backups`.
 *
 * The phone is the master copy, so a lost or broken phone would otherwise cost
 * every session. The file format is the same ZIP as "Backup speichern", so a
 * copy can also be restored through "Backup laden".
 *
 * Everything here works on plain [File] objects and takes the time as a
 * parameter, so rotation and reading back are testable without Android.
 */
object BackupAuto {

    /** How many daily copies stay on the phone. */
    const val KEEP = 7

    private const val PREFIX = "backup-"
    private const val SUFFIX = ".zip"
    private val stamp: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyyMMdd-HHmm")

    fun directory(filesDir: File): File = File(filesDir, "backups")

    /** `backup-20261214-1147.zip`. The name sorts chronologically. */
    fun fileName(nowMillis: Long, zone: ZoneId = ZoneId.systemDefault()): String =
        PREFIX + stamp.format(Instant.ofEpochMilli(nowMillis).atZone(zone)) + SUFFIX

    /** Existing copies, newest first. */
    fun list(dir: File): List<BackupFile> =
        (dir.listFiles() ?: emptyArray())
            .filter { it.isFile && it.name.startsWith(PREFIX) && it.name.endsWith(SUFFIX) }
            .map { BackupFile(it, it.lastModified(), it.length()) }
            .sortedByDescending { it.name }

    /** Delete all but the newest [keep] copies; returns the deleted files. */
    fun prune(dir: File, keep: Int = KEEP): List<File> {
        val all = list(dir)
        if (all.size <= keep) return emptyList()
        return all.drop(keep).mapNotNull { backup ->
            if (backup.file.delete()) backup.file else null
        }
    }

    /**
     * Write one copy through [writer] (normally `repo.exportFullBackup`).
     *
     * The ZIP is written next to the target first and renamed at the end, so a
     * killed process never leaves a half ZIP that looks like a good backup.
     */
    fun write(
        dir: File,
        nowMillis: Long = System.currentTimeMillis(),
        writer: (OutputStream) -> Unit,
    ): BackupFile {
        dir.mkdirs()
        val target = File(dir, fileName(nowMillis))
        val temp = File(dir, target.name + ".tmp")
        try {
            FileOutputStream(temp).use { stream -> writer(stream) }
            if (target.exists()) target.delete()
            if (!temp.renameTo(target)) {
                temp.copyTo(target, overwrite = true)
                temp.delete()
            }
        } finally {
            if (temp.exists()) temp.delete()
        }
        prune(dir)
        return BackupFile(target, target.lastModified(), target.length())
    }

    /** Open a copy and count what it holds. Never writes to the database. */
    fun verify(file: File): BackupCheck = try {
        val (metadata, samples) = FileInputStream(file).use { BackupArchive.read(it) }
        val content = BackupCodec.decode(metadata)
        BackupCheck(
            ok = true,
            sessions = content.sessions.size,
            laps = content.lapsBySession.values.sumOf { it.size },
            setups = content.setups.size,
            samples = samples.size,
        )
    } catch (exc: Exception) {
        BackupCheck(ok = false, error = exc.message ?: exc.javaClass.simpleName)
    }
}
