package com.lmulaptimer

import com.lmulaptimer.data.reasonUpdates
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ReasonBackfillTest {

    private fun bridgeLap(id: String, reasons: List<String>?): JSONObject = JSONObject().apply {
        put("id", id)
        put("lap_number", 3)
        if (reasons != null) put("invalid_reasons", JSONArray(reasons))
    }

    @Test
    fun reasonsAreTakenOnlyForStoredLaps() {
        val payload = JSONArray()
            .put(bridgeLap("lap-1", listOf("teleport")))
            .put(bridgeLap("lap-2", listOf("yellow")))

        val updates = reasonUpdates(setOf("lap-1"), payload)

        assertEquals(1, updates.size)
        assertEquals(listOf("teleport"), updates["lap-1"])
    }

    @Test
    fun emptyReasonListIsNotWritten() {
        val payload = JSONArray()
            .put(bridgeLap("lap-1", emptyList()))
            .put(bridgeLap("lap-2", null))

        assertTrue(reasonUpdates(setOf("lap-1", "lap-2"), payload).isEmpty())
    }

    @Test
    fun bridgeWithoutTheFieldChangesNothing() {
        val payload = JSONArray().put(JSONObject().put("id", "lap-1"))

        assertTrue(reasonUpdates(setOf("lap-1"), payload).isEmpty())
    }

    @Test
    fun unknownLapIdsAreIgnored() {
        val payload = JSONArray().put(bridgeLap("lap-9", listOf("short")))

        assertTrue(reasonUpdates(setOf("lap-1"), payload).isEmpty())
        assertTrue(reasonUpdates(emptySet(), payload).isEmpty())
    }

    @Test
    fun severalReasonsKeepTheirOrder() {
        val payload = JSONArray().put(bridgeLap("lap-1", listOf("teleport", "yellow", "slow")))

        assertEquals(listOf("teleport", "yellow", "slow"), reasonUpdates(setOf("lap-1"), payload)["lap-1"])
    }
}
