package com.lmulaptimer

import com.lmulaptimer.data.LapRow
import com.lmulaptimer.data.LapSamples
import com.lmulaptimer.data.TrackCatalog
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.cos
import kotlin.math.sin

class TrackCatalogTest {

    private fun lap(id: String, lapMs: Long, lapNumber: Int = 1) = LapRow(
        id = id,
        sessionId = "session",
        track = "Spa",
        car = "Test Car",
        sessionType = "practice",
        lapNumber = lapNumber,
        lapTimeMs = lapMs,
        sector1Ms = null,
        sector2Ms = null,
        sector3Ms = null,
        valid = true,
        outLap = false,
        fuelUsedL = 3.0,
        veUsed = 0.0,
        topSpeedKmh = 250.0,
        startedAt = 0L,
        airTempC = 20.0,
        trackTempC = 25.0,
    )

    private fun samples(
        stepM: Float = 10f,
        lengthM: Float = 1000f,
        brake: (Float) -> Float = { 0f },
        speed: (Float) -> Float = { 250f },
        extraTime: (Float) -> Float = { 0f },
        withPosition: Boolean = true,
    ): LapSamples {
        val count = (lengthM / stepM).toInt() + 1
        val time = FloatArray(count)
        val distance = FloatArray(count)
        val speedKmh = FloatArray(count)
        val throttle = FloatArray(count)
        val brakePedal = FloatArray(count)
        val gear = IntArray(count)
        val fuel = FloatArray(count)
        val virtualEnergy = FloatArray(count)
        val posX = FloatArray(count)
        val posZ = FloatArray(count)
        for (index in 0 until count) {
            val d = index * stepM
            distance[index] = d
            time[index] = d / 50f + extraTime(d)
            speedKmh[index] = speed(d)
            brakePedal[index] = brake(d)
            throttle[index] = 1f
            gear[index] = 4
            fuel[index] = 50f - d * 0.003f
            virtualEnergy[index] = 1f
            if (withPosition) {
                posX[index] = 100f * cos(index / 20f)
                posZ[index] = 100f * sin(index / 20f)
            }
        }
        return LapSamples(
            timeS = time,
            distanceM = distance,
            speedKmh = speedKmh,
            throttle = throttle,
            brake = brakePedal,
            gear = gear,
            fuelL = fuel,
            virtualEnergy = virtualEnergy,
            posX = posX,
            posZ = posZ,
        )
    }

    @Test
    fun emptyBrakeTraceHasNoZones() {
        val trace = samples()
        assertTrue(TrackCatalog.brakeZones(trace).isEmpty())
    }

    @Test
    fun oneBrakingZoneReportsStartEndAndApex() {
        val trace = samples(
            brake = { d -> if (d >= 100f && d <= 190f) 0.8f else 0f },
            speed = { d -> if (d >= 100f && d <= 300f) 250f - (d - 100f) * 0.5f else 250f },
        )
        val zones = TrackCatalog.brakeZones(trace)
        assertEquals(1, zones.size)
        assertEquals(100f, zones[0].startM, 0.001f)
        assertEquals(200f, zones[0].endM, 0.001f)
        assertEquals(190f, zones[0].apexM, 0.001f)
        assertEquals(100f, zones[0].lengthM, 0.001f)
    }

    @Test
    fun shortBrakeTapIsNotAZone() {
        val trace = samples(brake = { d -> if (d >= 500f && d <= 510f) 0.8f else 0f })
        assertTrue(TrackCatalog.brakeZones(trace).isEmpty())
    }

    @Test
    fun twoZonesAreFoundInOrder() {
        val trace = samples(
            brake = { d ->
                when {
                    d >= 100f && d <= 200f -> 0.7f
                    d >= 600f && d <= 760f -> 0.9f
                    else -> 0f
                }
            },
        )
        val zones = TrackCatalog.brakeZones(trace)
        assertEquals(2, zones.size)
        assertEquals(100f, zones[0].startM, 0.001f)
        assertEquals(600f, zones[1].startM, 0.001f)
    }

    @Test
    fun timeLossWindowBecomesHotspot() {
        val reference = samples()
        val slower = samples(
            extraTime = { d ->
                when {
                    d <= 500f -> 0f
                    d >= 600f -> 0.5f
                    else -> (d - 500f) / 100f * 0.5f
                }
            },
        )
        val hotspots = TrackCatalog.hotspots(reference, listOf(slower))
        assertEquals(1, hotspots.size)
        assertEquals(500f, hotspots[0].fromM, 0.001f)
        assertEquals(600f, hotspots[0].toM, 0.001f)
        assertEquals(550f, hotspots[0].centerM, 0.001f)
        assertEquals(1, hotspots[0].laps)
        assertTrue(hotspots[0].meanLossS in 0.40f..0.50f)
    }

    @Test
    fun noHotspotsWithoutSecondLap() {
        val reference = samples()
        assertTrue(TrackCatalog.hotspots(reference, emptyList()).isEmpty())
    }

    @Test
    fun learnUsesFastestLapAsReference() {
        val fast = lap("fast", 100_000L, lapNumber = 2)
        val slow = lap("slow", 101_500L, lapNumber = 3)
        val trace = samples(brake = { d -> if (d >= 100f && d <= 190f) 0.8f else 0f })
        val learning = TrackCatalog.learn("Spa", listOf(slow to trace, fast to trace))
        assertTrue(learning != null)
        learning!!
        assertEquals("fast", learning.referenceLapId)
        assertEquals(2, learning.referenceLapNumber)
        assertEquals(2, learning.lapsUsed)
        assertEquals(1000f, learning.lapLengthM, 0.001f)
        assertEquals(1, learning.zones.size)
    }

    @Test
    fun learnIgnoresLapsWithoutWorldPositions() {
        val blind = lap("blind", 100_000L)
        val trace = samples(withPosition = false)
        assertNull(TrackCatalog.learn("Spa", listOf(blind to trace)))
    }

    @Test
    fun learnWithoutLapsReturnsNull() {
        assertNull(TrackCatalog.learn("Spa", emptyList()))
    }
}
