package com.lmulaptimer

import com.lmulaptimer.data.Db
import com.lmulaptimer.data.LapRow
import com.lmulaptimer.data.SessionRow
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PersonalBestsDbTest {

    private fun lap(
        id: String,
        lapNumber: Int,
        lapTimeMs: Long,
        valid: Boolean = true,
        outLap: Boolean = false,
        rain: Double = 0.0,
    ) = LapRow(
        id = id,
        sessionId = "session-1",
        track = "Circuit de la Sarthe",
        car = "Ferrari 499P",
        sessionType = "Race",
        lapNumber = lapNumber,
        lapTimeMs = lapTimeMs,
        sector1Ms = null,
        sector2Ms = null,
        sector3Ms = null,
        valid = valid,
        outLap = outLap,
        fuelUsedL = 3.1,
        veUsed = 0.031,
        topSpeedKmh = 320.0,
        startedAt = 1_000L + lapNumber,
        airTempC = 21.5,
        trackTempC = 28.0,
        rain = rain,
    )

    private fun session() = SessionRow(
        id = "session-1",
        startedAt = 1_000L,
        track = "Circuit de la Sarthe",
        car = "Ferrari 499P",
        carClass = "Hypercar",
        sessionType = "Race",
        lapCount = 5,
        bestLapMs = null,
        synced = false,
    )

    @Test
    fun bestLapKeepsCarClassFromSession() {
        val db = Db(RuntimeEnvironment.getApplication())
        try {
            db.upsertSession(session())
            db.upsertLaps(
                listOf(
                    lap("lap-1", 1, 220_000L, outLap = true),
                    lap("lap-2", 2, 210_000L),
                    lap("lap-3", 3, 209_500L),
                    lap("lap-4", 4, 200_000L, valid = false),
                    lap("lap-5", 5, 240_000L, rain = 0.5),
                )
            )

            val bests = db.personalBests()

            assertEquals(2, bests.size)
            val dry = bests.first { !it.wet }
            val wet = bests.first { it.wet }
            assertEquals("Hypercar", dry.carClass)
            assertEquals(209_500L, dry.bestMs)
            assertEquals(2, dry.lapCount)
            assertEquals(1_003L, dry.lastAt)
            assertEquals("Hypercar", wet.carClass)
            assertEquals(240_000L, wet.bestMs)
            assertEquals(1, wet.lapCount)
        } finally {
            db.close()
        }
    }
}
