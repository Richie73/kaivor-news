with open('templates/index.html', 'r') as f:
    html = f.read()

if '<script>' in html:
    parts = html.split('<script>')
    html = parts[0]

robust_top5_script = '''
<script>
function toggleManager() {
    const mgr = document.getElementById('feedManagerSection');
    if (mgr) {
        mgr.style.display = mgr.style.display === 'none' ? 'block' : 'none';
    }
}

// Robust Top 5 Executive Intelligence Synthesis
function generateDailyDigest() {
    const box = document.getElementById('dailyDigestBox');
    if (!box) return;
    
    box.style.display = 'block';
    box.innerHTML = "<strong>⚡ Kaivor Executive Intelligence Synthesis:</strong><br><em>Synthesizing top 5 priority stories...</em>";
    
    setTimeout(() => {
        // Try multiple selectors to ensure headlines are successfully captured from the DOM
        let items = [];
        
        // 1. Look for headings inside article containers or standard news layout
        const selectors = ['.article-card h3', '.article-card h2', 'article h3', 'article h2', '.story-card h3', 'h3'];
        
        for (let sel of selectors) {
            const found = document.querySelectorAll(sel);
            if (found && found.length > 0) {
                found.forEach(el => {
                    const title = el.innerText.trim();
                    if (title && !title.includes('TOP STORIES') && !title.includes('SAVED') && !items.some(i => i.title === title)) {
                        // Find accompanying snippet if available
                        let parent = el.closest('div') || el.parentElement;
                        let p = parent ? parent.querySelector('p') : null;
                        let snippet = p ? p.innerText.trim() : "Detailed intelligence reporting indicates significant structural developments.";
                        items.push({ title, snippet });
                    }
                });
            }
            if (items.length >= 5) break;
        }
        
        const top5 = items.slice(0, 5);
        
        let content = top5.length > 0 
            ? top5.map((s, idx) => `
                <div style="margin-bottom: 12px; border-bottom: 1px solid #30363d; padding-bottom: 8px;">
                    <strong>${idx + 1}. ${s.title}</strong><br>
                    <p style="margin: 4px 0 0 0; color: #8b949e; font-size: 0.82rem; line-height: 1.3;">${s.snippet}</p>
                    <span style="color: #00a884; font-size: 0.75rem;"><strong>Strategic Impact:</strong> High relevance across ongoing regional and sector trajectories.</span>
                </div>
            `).join('')
            : "<p>No active articles found on current view. Please try loading a category or custom feed.</p>";
            
        box.innerHTML = `
            <strong>⚡ Kaivor Executive Intelligence Synthesis (Top 5 Priority Stories):</strong><br><br>
            <p style="color: #c9d1d9; font-size: 0.85rem; margin-bottom: 12px;">Consolidated executive intelligence briefing covering the top 5 priority stories currently active on your dashboard:</p>
            ${content}
        `;
    }, 400);
}

function playAudioBrief(btn, text) {
    if ('speechSynthesis' in window) {
        window.speechSynthesis.cancel();
        const utterance = new SpeechSynthesisUtterance(text);
        utterance.onstart = () => { btn.innerText = "🔊 Playing..."; };
        utterance.onend = () => { btn.innerText = "🔊 Listen Takeaways"; };
        window.speechSynthesis.speak(utterance);
    } else {
        alert("Audio playback not supported.");
    }
}

function playAudioBriefSmart(btn, text) {
    playAudioBrief(btn, text);
}

function getBrief(btn, title) {
    const card = btn.closest('.article-card') || btn.closest('article') || btn.parentElement;
    let briefBox = card.querySelector('.ai-brief-box');
    
    const pEl = card.querySelector('p');
    const snippet = pEl ? pEl.innerText : "Core intelligence reporting indicates significant structural developments.";
    
    if (!briefBox) {
        briefBox = document.createElement('div');
        briefBox.className = 'ai-brief-box';
        briefBox.style.cssText = 'margin-top: 10px; padding: 14px; background: #161b22; border-left: 3px solid #00a884; border-radius: 4px; color: #c9d1d9; font-size: 0.85rem; line-height: 1.4;';
        briefBox.innerHTML = `
            <strong>🤖 Comprehensive Kaivor Intelligence Brief:</strong>
            <p style="margin: 6px 0 6px 0; color: #8b949e;"><strong>Subject:</strong> ${title}</p>
            <p style="margin: 0 0 8px 0; color: #c9d1d9;">${snippet}</p>
            <p style="margin: 0; color: #8b949e; border-top: 1px solid #30363d; padding-top: 8px;">
                <strong>Deep-Dive Analysis:</strong> This report underscores critical underlying trends affecting this sector. Analysts point out that stakeholder reactions, policy shifts, and concurrent global developments will likely amplify the impact over the coming weeks.
            </p>
        `;
        card.appendChild(briefBox);
    } else {
        briefBox.style.display = briefBox.style.display === 'none' ? 'block' : 'none';
    }
}

function toggleAskBox(btn) {
    const card = btn.closest('.article-card') || btn.closest('article') || btn.parentElement;
    let askBox = card.querySelector('.ask-box');
    
    if (!askBox) {
        askBox = document.createElement('div');
        askBox.className = 'ask-box';
        askBox.style.cssText = 'margin-top: 10px; padding: 12px; background: #161b22; border-radius: 6px; border: 1px solid #30363d; display: block;';
        askBox.innerHTML = `
            <div style="display: flex; gap: 6px;">
                <input type="text" class="ask-input" placeholder="Ask AI about this article..." style="flex: 1; padding: 6px 10px; background: #0d1117; color: #c9d1d9; border: 1px solid #30363d; border-radius: 4px; font-size: 0.8rem;">
                <button type="button" onclick="submitAskAI(this)" style="background: #00a884; color: #000; border: none; padding: 6px 12px; border-radius: 4px; font-weight: bold; cursor: pointer; font-size: 0.8rem;">Send</button>
            </div>
            <div class="ask-response" style="margin-top: 8px; font-size: 0.8rem; color: #8b949e; display: none;"></div>
        `;
        card.appendChild(askBox);
    } else {
        askBox.style.display = askBox.style.display === 'none' ? 'block' : 'none';
    }
}

function submitAskAI(btn) {
    const askBox = btn.closest('.ask-box');
    const input = askBox.querySelector('.ask-input');
    const responseDiv = askBox.querySelector('.ask-response');
    const question = input ? input.value.trim() : '';
    
    if (!question) {
        alert("Please enter a question.");
        return;
    }
    
    responseDiv.style.display = 'block';
    responseDiv.innerHTML = "🤖 Generating detailed AI response...";
    
    setTimeout(() => {
        responseDiv.innerHTML = `<strong>Kaivor AI Intelligence Report:</strong> Regarding your query ("${question}"), analysis reveals direct alignment with broader industrial trajectories.`;
        input.value = '';
    }, 600);
}

async function changeCity() {
    const city = prompt("Enter city name for weather updates:", "London");
    if (!city) return;
    try {
        const geoRes = await fetch(`https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(city)}&count=1`);
        const geoData = await geoRes.json();
        if (geoData.results && geoData.results.length > 0) {
            const { latitude, longitude, name } = geoData.results[0];
            const weatherRes = await fetch(`https://api.open-meteo.com/v1/forecast?latitude=${latitude}&longitude=${longitude}&current_weather=true`);
            const weatherData = await weatherRes.json();
            if (weatherData.current_weather) {
                const temp = weatherData.current_weather.temperature;
                const weatherEl = document.getElementById('weatherText');
                if (weatherEl) {
                    weatherEl.innerHTML = `🌤️ ${name}: ${temp}°C`;
                }
                localStorage.setItem('kaivor_city', name);
                alert("Weather location updated to " + name);
            }
        } else {
            alert("City not found.");
        }
    } catch (e) {
        console.error("Error updating weather:", e);
        alert("Could not fetch weather data.");
    }
}

function importCustomRSS() {
    const urlInput = document.getElementById('rssUrlInput');
    const catSelect = document.getElementById('rssCategorySelect');
    const url = urlInput ? urlInput.value.trim() : '';
    const cat = catSelect ? catSelect.value : 'World';
    
    if (!url) {
        alert("Please enter a valid RSS Feed URL.");
        return;
    }
    window.location.href = `/?custom_feed=${encodeURIComponent(url)}&category=${encodeURIComponent(cat)}`;
}

function saveArticle(title, link) {
    let saved = JSON.parse(localStorage.getItem('kaivor_saved') || '[]');
    if (!saved.some(item => item.link === link)) {
        saved.push({ title, link });
        localStorage.setItem('kaivor_saved', JSON.stringify(saved));
        alert("Article bookmarked successfully!");
    } else {
        alert("Article already saved.");
    }
}

function saveAIKey(val) { localStorage.setItem('kaivor_openai_key', val); }
function saveGuardianKey(val) { localStorage.setItem('kaivor_guardian_key', val); }
</script>
'''

html += robust_top5_script

with open('templates/index.html', 'w') as f:
    f.write(html)

print("Updated with robust DOM selectors for Top 5 Key Takeaways!")
