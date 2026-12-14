package com.lmulaptimer.data

/**
 * Learned track knowledge for one circuit, built only from the local archive:
 * the shape of the fastest lap that has world positions, its braking zones and
 * the distance windows where the other laps lose time again and again.
 */
data class BrakeZone(
    val startM: Float,
    val endM: Float,
    val apexM: Float,
    val minSpeedKmh: Float,
) {
    val lengthM: Float get() = (endM - startM).coerceAtLeast(0f)
}

data class TrackHotspot(
    val fromM: Float,
    val toM: Float,
    val centerM: Float,
    val meanLossS: Float,
    val laps: Int,
)

data class TrackLearning(
    val track: String,
    val referenceLapId: String,
    val referenceLapNumber: Int,
    val referenceLapMs: Long,
    val lapLengthM: Float,
    val lapsUsed: Int,
    val samples: LapSamples,
    val zones: List<BrakeZone>,
    val hotspots: List<TrackHotspot>,
)

object TrackCatalog {
    /** Width of one hotspot window in metres. */
    const val WINDOW_M = 100f

    /** Brake pedal above this value counts as braking. */
    const val BRAKE_THRESHOLD = 0.2f

    /** Shorter brake taps are traffic, not a braking point. */
    const val MIN_ZONE_M = 30f

    /** Losses below this are noise, not a hotspot. */
    private const val MIN_LOSS_S = 0.02f

    /**
     * Braking zones of one lap: contiguous stretches with brake above
     * [threshold]. Each zone reports its apex (lowest speed) so the map can put
     * a tick on the real braking point instead of the start of the trace.
     */
    fun brakeZones(
        samples: LapSamples,
        threshold: Float = BRAKE_THRESHOLD,
        minLengthM: Float = MIN_ZONE_M,
    ): List<BrakeZone> {
        val count = minOf(
            samples.count,
            samples.brake.size,
            samples.distanceM.size,
            samples.speedKmh.size,
        )
        if (count < 2) return emptyList()

        val zones = ArrayList<BrakeZone>()
        var inZone = false
        var startM = 0f
        var apexM = 0f
        var minSpeed = Float.MAX_VALUE
        var previousDistance = samples.distanceM[0]

        for (index in 0 until count) {
            val distance = samples.distanceM[index]
            // A jump backwards means a reset or a telemetry gap: close the zone.
            val reset = distance + 1f < previousDistance
            previousDistance = distance
            val braking = !reset && samples.brake[index] > threshold
            if (reset && inZone) {
                inZone = false
                if (distance - startM >= minLengthM) zones += BrakeZone(startM, distance, apexM, minSpeed)
            }
            if (braking) {
                if (!inZone) {
                    inZone = true
                    startM = distance
                    apexM = distance
                    minSpeed = samples.speedKmh[index]
                } else if (samples.speedKmh[index] < minSpeed) {
                    minSpeed = samples.speedKmh[index]
                    apexM = distance
                }
            } else if (inZone) {
                inZone = false
                if (distance - startM >= minLengthM) zones += BrakeZone(startM, distance, apexM, minSpeed)
            }
        }
        if (inZone) {
            val end = samples.distanceM[count - 1]
            if (end - startM >= minLengthM) zones += BrakeZone(startM, end, apexM, minSpeed)
        }
        return zones
    }

    /**
     * Time losses that show up again and again: [others] are compared with
     * [reference] on a [windowM] grid, and each window reports the mean loss and
     * the number of laps that lost time there. Positive means slower.
     */
    fun hotspots(
        reference: LapSamples,
        others: List<LapSamples>,
        windowM: Float = WINDOW_M,
        limit: Int = 3,
    ): List<TrackHotspot> {
        if (others.isEmpty() || windowM <= 0f || limit <= 0) return emptyList()
        val windows = LinkedHashMap<Int, MutableList<Float>>()
        for (other in others) {
            val delta = Samples.delta(reference, other)
            if (delta.size < 2) continue
            val first = HashMap<Int, Float>()
            val last = HashMap<Int, Float>()
            delta.forEach { point ->
                val key = (point.distanceM / windowM).toInt()
                if (!first.containsKey(key)) first[key] = point.deltaS
                last[key] = point.deltaS
            }
            for (key in first.keys) {
                val loss = (last[key] ?: 0f) - (first[key] ?: 0f)
                windows.getOrPut(key) { ArrayList() }.add(loss)
            }
        }
        return windows.entries
            .map { (key, losses) ->
                TrackHotspot(
                    fromM = key * windowM,
                    toM = (key + 1) * windowM,
                    centerM = key * windowM + windowM / 2f,
                    meanLossS = losses.average().toFloat(),
                    laps = losses.size,
                )
            }
            .filter { it.meanLossS > MIN_LOSS_S }
            .sortedWith(compareByDescending<TrackHotspot> { it.meanLossS }.thenByDescending { it.laps })
            .take(limit)
    }

    /**
     * Builds the learned map for one track. Only laps with cached samples are
     * passed in. Returns null when no lap carries world positions, because
     * then there is nothing to draw.
     */
    fun learn(
        track: String,
        entries: List<Pair<LapRow, LapSamples>>,
        windowM: Float = WINDOW_M,
        limit: Int = 3,
    ): TrackLearning? {
        val usable = entries.filter { (lap, samples) ->
            lap.lapTimeMs > 0 && samples.count >= 20 && Samples.track(samples) != null
        }
        if (usable.isEmpty()) return null
        val reference = usable.minByOrNull { it.first.lapTimeMs } ?: return null
        val others = usable.filter { it.first.id != reference.first.id }.map { it.second }
        val distances = reference.second.distanceM
        return TrackLearning(
            track = track,
            referenceLapId = reference.first.id,
            referenceLapNumber = reference.first.lapNumber,
            referenceLapMs = reference.first.lapTimeMs,
            lapLengthM = if (distances.isEmpty()) 0f else distances[distances.size - 1],
            lapsUsed = usable.size,
            samples = reference.second,
            zones = brakeZones(reference.second),
            hotspots = hotspots(reference.second, others, windowM, limit),
        )
    }
}
