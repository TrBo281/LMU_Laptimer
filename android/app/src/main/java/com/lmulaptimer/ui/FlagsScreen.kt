package com.lmulaptimer.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lmulaptimer.data.Live
import com.lmulaptimer.data.Repo
import kotlinx.coroutines.flow.collect

@Composable
fun FlagsScreen(repo: Repo, onOpenSettings: () -> Unit) {
    var live by remember { mutableStateOf<Live?>(null) }
    var reachable by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) {
        repo.liveUpdates().collect { snapshot ->
            reachable = snapshot != null
            val previous = live
            if (snapshot == null || previous == null ||
                previous.connected != snapshot.connected ||
                previous.flag != snapshot.flag ||
                previous.flagDetail != snapshot.flagDetail ||
                previous.sectorFlags != snapshot.sectorFlags
            ) {
                live = snapshot
            }
        }
    }

    val data = live
    if (!reachable) {
        Column(
            Modifier.fillMaxSize().padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Panel(Modifier.fillMaxWidth()) {
                Text(
                    "Keine Verbindung zur Bridge. Prüfe, ob die Bridge auf dem PC läuft und ob URL und Token stimmen.",
                    fontSize = 13.sp,
                    color = TextDim,
                )
                Button(
                    onClick = onOpenSettings,
                    colors = ButtonDefaults.buttonColors(containerColor = Lime, contentColor = Bg),
                ) {
                    Text("Bridge einrichten")
                }
            }
        }
        return
    }
    if (data == null || !data.connected) {
        Column(
            Modifier.fillMaxSize().padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Panel(Modifier.fillMaxWidth()) {
                Text(
                    "Bridge erreichbar, aber LMU liefert noch keine Telemetrie. Sobald du auf der Strecke bist, erscheint die Flagge hier.",
                    fontSize = 13.sp,
                    color = TextDim,
                )
            }
        }
        return
    }

    val style = flagStyle(data.flag)
    Box(
        Modifier
            .fillMaxSize()
            .background(style.color)
            .padding(12.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = style.label,
                fontSize = if (style.label.length > 7) 56.sp else 96.sp,
                fontWeight = FontWeight.Black,
                color = Bg,
                textAlign = TextAlign.Center,
                maxLines = 1,
            )
            if (data.flagDetail.isNotBlank()) {
                Text(
                    text = data.flagDetail,
                    fontSize = 20.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = Bg.copy(alpha = 0.75f),
                    textAlign = TextAlign.Center,
                )
            }
        }
        Row(
            Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            repeat(3) { index ->
                val yellow = data.sectorFlags.getOrElse(index) { 0 } != 0
                val sectorColor = if (yellow) Warn else TextMain
                Box(
                    Modifier
                        .weight(1f)
                        .clip(RoundedCornerShape(10.dp))
                        .background(Bg.copy(alpha = 0.8f))
                        .border(1.dp, sectorColor.copy(alpha = 0.7f), RoundedCornerShape(10.dp))
                        .padding(vertical = 10.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("S${index + 1}", fontSize = 11.sp, color = TextDim, fontWeight = FontWeight.Bold)
                        Text(
                            if (yellow) "GELB" else "FREI",
                            fontSize = 12.sp,
                            color = sectorColor,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
            }
        }
    }
}
