package com.lmulaptimer.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lmulaptimer.data.BrakeZone
import com.lmulaptimer.data.LapSamples
import com.lmulaptimer.data.LocalDeltaPoint
import com.lmulaptimer.data.Samples
import com.lmulaptimer.data.TrackHotspot
import com.lmulaptimer.data.TrackSample
import com.lmulaptimer.data.TrackShape
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.sqrt

/**
 * Canvas map from the world positions recorded in the samples. No map tiles,
 * no network: enough to recognise braking zones and compare two lines.
 */
@Composable
fun TrackMap(
    samples: LapSamples,
    modifier: Modifier = Modifier,
    secondary: LapSamples? = null,
    highlights: List<LocalDeltaPoint> = emptyList(),
    cursorDistanceM: Float? = null,
    brakeZones: List<BrakeZone> = emptyList(),
    hotspots: List<TrackHotspot> = emptyList(),
    highlightedHotspot: Int? = null,
    height: androidx.compose.ui.unit.Dp = 230.dp,
) {
    val primary = Samples.track(samples) ?: return
    val second = secondary?.let { Samples.track(it) }
    val highlightColor = Bad
    val primaryColor = Cyan
    val secondaryColor = Lime
    val gridColor = Line
    val startColor = Lime
    val brakeColor = Warn
    val hotspotColor = Bad

    Column(modifier.fillMaxWidth()) {
        Canvas(Modifier.fillMaxWidth().height(height)) {
            val shape = primary
            val spanX = max(1f, shape.maxX - shape.minX)
            val spanZ = max(1f, shape.maxZ - shape.minZ)
            val scale = minOf(size.width / spanX, size.height / spanZ) * 0.88f
            val offsetX = (size.width - spanX * scale) / 2f
            val offsetZ = (size.height - spanZ * scale) / 2f
            fun point(x: Float, z: Float): Offset = Offset(
                offsetX + (x - shape.minX) * scale,
                size.height - offsetZ - (z - shape.minZ) * scale,
            )

            for (index in 1..3) {
                val y = size.height * index / 4f
                drawLine(gridColor.copy(alpha = 0.35f), Offset(0f, y), Offset(size.width, y), 1f)
            }

            fun DrawScope.drawShape(track: TrackShape, color: Color, width: Float) {
                val path = Path()
                track.points.forEachIndexed { index, sample ->
                    val p = point(sample.x, sample.z)
                    if (index == 0) path.moveTo(p.x, p.y) else path.lineTo(p.x, p.y)
                }
                drawPath(path, color, style = Stroke(width = width))
            }

            if (second != null && second.hasPosition) {
                // The second lap is drawn first so the primary line stays visible.
                drawShape(second, secondaryColor.copy(alpha = 0.65f), 3.dp.toPx())
            }
            drawShape(shape, primaryColor, 3.5.dp.toPx())

            val startPoint = shape.points.firstOrNull()
            if (startPoint != null) {
                val p = point(startPoint.x, startPoint.z)
                drawCircle(startColor, 6.dp.toPx(), p)
                drawCircle(Color.Black.copy(alpha = 0.4f), 10.dp.toPx(), p, style = Stroke(1.dp.toPx()))
            }

            if (cursorDistanceM != null && shape.points.isNotEmpty()) {
                val closest = shape.points.minByOrNull { kotlin.math.abs(it.distanceM - cursorDistanceM) }
                if (closest != null) {
                    val p = point(closest.x, closest.z)
                    drawCircle(Color.White, 5.dp.toPx(), p)
                    drawCircle(Color.White.copy(alpha = 0.35f), 11.dp.toPx(), p, style = Stroke(1.5.dp.toPx()))
                }
            }

            for (hotspot in highlights) {
                val closest = shape.points.minByOrNull { kotlin.math.abs(it.distanceM - hotspot.distanceM) }
                if (closest != null) {
                    val p = point(closest.x, closest.z)
                    drawCircle(highlightColor.copy(alpha = 0.9f), 7.dp.toPx(), p)
                    drawCircle(highlightColor.copy(alpha = 0.25f), 14.dp.toPx(), p)
                }
            }

            // Braking points: a short tick across the line at the apex distance.
            for (zone in brakeZones) {
                val index = nearestIndex(shape.points, zone.apexM)
                val here = shape.points.getOrNull(index) ?: continue
                val ahead = shape.points.getOrNull(index + 1) ?: here
                val behind = shape.points.getOrNull(index - 1) ?: here
                val p = point(here.x, here.z)
                val q1 = point(ahead.x, ahead.z)
                val q2 = point(behind.x, behind.z)
                val dx = q1.x - q2.x
                val dy = q1.y - q2.y
                val length = sqrt(dx * dx + dy * dy).coerceAtLeast(0.001f)
                val nx = -dy / length
                val ny = dx / length
                val half = 8.dp.toPx()
                drawLine(
                    brakeColor,
                    Offset(p.x - nx * half, p.y - ny * half),
                    Offset(p.x + nx * half, p.y + ny * half),
                    2.dp.toPx(),
                )
            }

            // Learned hotspots: numbered dots, ring around the selected one.
            hotspots.forEachIndexed { index, hotspot ->
                val nearest = nearestIndex(shape.points, hotspot.centerM)
                val sample = shape.points.getOrNull(nearest) ?: return@forEachIndexed
                val p = point(sample.x, sample.z)
                val active = highlightedHotspot == index
                drawCircle(hotspotColor.copy(alpha = if (active) 1f else 0.85f), if (active) 9.dp.toPx() else 6.dp.toPx(), p)
                drawCircle(hotspotColor.copy(alpha = 0.25f), if (active) 18.dp.toPx() else 12.dp.toPx(), p)
                if (active) {
                    drawCircle(Color.White, 3.dp.toPx(), p)
                }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            if (secondary != null) {
                Text("■ Lap A", color = Cyan, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                Text("■ Lap B", color = Lime, fontSize = 10.sp, fontWeight = FontWeight.Bold)
            } else {
                Text("■ Start/Ziel", color = Lime, fontSize = 10.sp)
                Text("■ schnell", color = Cyan, fontSize = 10.sp)
            }
            if (highlights.isNotEmpty()) Text("● Zeitverlust", color = Bad, fontSize = 10.sp)
            if (brakeZones.isNotEmpty()) Text("▏ Bremspunkt", color = Warn, fontSize = 10.sp)
            if (hotspots.isNotEmpty()) Text("● Hotspot", color = Bad, fontSize = 10.sp, fontWeight = FontWeight.Bold)
            Spacer(Modifier.weight(1f))
            Text("GPS-Rohdaten · keine Kartenkacheln", color = TextDim, fontSize = 9.sp)
        }
    }
}

private fun nearestIndex(points: List<TrackSample>, distance: Float): Int {
    var best = 0
    var bestDelta = Float.MAX_VALUE
    points.forEachIndexed { index, sample ->
        val delta = abs(sample.distanceM - distance)
        if (delta < bestDelta) {
            bestDelta = delta
            best = index
        }
    }
    return best
}
