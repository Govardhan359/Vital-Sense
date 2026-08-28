// ============================================
// VITAL SENSE - ENHANCED SERVER WITH ALERTS
// Save this as: server.js
// ============================================

const express = require('express');
const bodyParser = require('body-parser');
const cors = require('cors');
const bcrypt = require('bcrypt');
const session = require('express-session');
const path = require('path');
const fs = require('fs');

const app = express();
const PORT = 3000;

// ============ MIDDLEWARE ============
app.use(cors({
    origin: 'http://localhost:3000',
    credentials: true
}));
app.use(bodyParser.json());
app.use(bodyParser.urlencoded({ extended: true }));
app.use(session({
    secret: 'vital-sense-secret-key-2024-secure',
    resave: false,
    saveUninitialized: false,
    cookie: { 
        secure: false,
        httpOnly: true,
        maxAge: 24 * 60 * 60 * 1000
    }
}));

// ============ IN-MEMORY STORAGE ============
let users = [];
let vitalsHistory = {};
let medications = {};
let emergencyContacts = {};
let userProfiles = {};
let notificationSettings = {};
let medicationAlerts = {};

// ============ AUTHENTICATION MIDDLEWARE ============
function requireAuth(req, res, next) {
    if (!req.session.userId) {
        return res.status(401).json({ 
            success: false, 
            message: 'Authentication required. Please login first.' 
        });
    }
    next();
}

// ============ AUTHENTICATION ROUTES ============
app.post('/api/auth/register', async (req, res) => {
    try {
        const { username, email, password, fullName } = req.body;

        if (!username || !email || !password) {
            return res.status(400).json({ 
                success: false, 
                message: 'Username, email, and password are required' 
            });
        }

        if (password.length < 6) {
            return res.status(400).json({ 
                success: false, 
                message: 'Password must be at least 6 characters long' 
            });
        }

        const existingUser = users.find(u => 
            u.username.toLowerCase() === username.toLowerCase() || 
            u.email.toLowerCase() === email.toLowerCase()
        );

        if (existingUser) {
            return res.status(400).json({ 
                success: false, 
                message: 'Username or email already exists' 
            });
        }

        const hashedPassword = await bcrypt.hash(password, 10);

        const newUser = {
            id: Date.now(),
            username: username.trim(),
            email: email.trim().toLowerCase(),
            fullName: fullName ? fullName.trim() : username.trim(),
            password: hashedPassword,
            createdAt: new Date().toISOString()
        };

        users.push(newUser);
        vitalsHistory[newUser.id] = [];
        medications[newUser.id] = [];
        emergencyContacts[newUser.id] = [];
        userProfiles[newUser.id] = {
            phone: '',
            age: null,
            medicalConditions: []
        };
        notificationSettings[newUser.id] = {
            email: true,
            sms: true,
            emergency: true
        };

        console.log(`✅ New user registered: ${newUser.username}`);

        res.json({ 
            success: true, 
            message: 'Registration successful! Please login.',
            user: {
                id: newUser.id,
                username: newUser.username,
                email: newUser.email,
                fullName: newUser.fullName
            }
        });
    } catch (error) {
        console.error('Registration error:', error);
        res.status(500).json({ 
            success: false, 
            message: 'Registration failed. Please try again.' 
        });
    }
});

app.post('/api/auth/login', async (req, res) => {
    try {
        const { username, password } = req.body;

        if (!username || !password) {
            return res.status(400).json({ 
                success: false, 
                message: 'Username and password are required' 
            });
        }

        const user = users.find(u => 
            u.username.toLowerCase() === username.toLowerCase()
        );

        if (!user) {
            return res.status(401).json({ 
                success: false, 
                message: 'Invalid username or password' 
            });
        }

        const isPasswordValid = await bcrypt.compare(password, user.password);

        if (!isPasswordValid) {
            return res.status(401).json({ 
                success: false, 
                message: 'Invalid username or password' 
            });
        }

        req.session.userId = user.id;
        req.session.username = user.username;

        console.log(`✅ User logged in: ${user.username}`);

        res.json({ 
            success: true, 
            message: 'Login successful',
            user: {
                id: user.id,
                username: user.username,
                email: user.email,
                fullName: user.fullName
            }
        });
    } catch (error) {
        console.error('Login error:', error);
        res.status(500).json({ 
            success: false, 
            message: 'Login failed. Please try again.' 
        });
    }
});

app.post('/api/auth/logout', (req, res) => {
    const username = req.session.username;
    req.session.destroy((err) => {
        if (err) {
            console.error('Logout error:', err);
            return res.status(500).json({ 
                success: false, 
                message: 'Logout failed' 
            });
        }
        console.log(`✅ User logged out: ${username}`);
        res.json({ 
            success: true, 
            message: 'Logged out successfully' 
        });
    });
});

app.get('/api/auth/status', (req, res) => {
    if (req.session.userId) {
        const user = users.find(u => u.id === req.session.userId);
        if (user) {
            return res.json({ 
                authenticated: true,
                user: {
                    id: user.id,
                    username: user.username,
                    email: user.email,
                    fullName: user.fullName
                }
            });
        }
    }
    res.json({ authenticated: false });
});

// ============ VITALS ROUTES ============
app.post('/api/vitals', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const { heartRate, spo2, stressLevel } = req.body;
        
        if (!heartRate || !spo2 || stressLevel === undefined) {
            return res.status(400).json({ 
                success: false, 
                message: 'All vital parameters are required' 
            });
        }

        const vitalData = {
            heartRate: parseInt(heartRate),
            spo2: parseInt(spo2),
            stressLevel: parseInt(stressLevel),
            timestamp: new Date().toISOString(),
            stressScore: calculateStressScore(heartRate, spo2, stressLevel)
        };
        
        if (!vitalsHistory[userId]) {
            vitalsHistory[userId] = [];
        }
        
        vitalsHistory[userId].push(vitalData);
        
        if (vitalsHistory[userId].length > 50) {
            vitalsHistory[userId] = vitalsHistory[userId].slice(-50);
        }

        // Check for emergency conditions
        checkEmergencyConditions(userId, vitalData);
        
        console.log(`📊 Vitals logged: User ${req.session.username} - HR=${heartRate}, SpO2=${spo2}, Stress=${stressLevel}`);
        
        res.json({ 
            success: true, 
            data: vitalData,
            message: 'Vitals recorded successfully'
        });
    } catch (error) {
        console.error('Vitals submission error:', error);
        res.status(500).json({ 
            success: false, 
            message: 'Failed to record vitals' 
        });
    }
});

app.get('/api/vitals', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const userVitals = vitalsHistory[userId] || [];
        res.json(userVitals);
    } catch (error) {
        console.error('Vitals retrieval error:', error);
        res.status(500).json([]);
    }
});

// ============ MEDICATIONS ROUTES ============
app.post('/api/medications', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const { name, time, dosage, frequency, notes } = req.body;

        if (!name || !time || !dosage) {
            return res.status(400).json({ 
                success: false, 
                message: 'Medicine name, time, and dosage are required' 
            });
        }
        
        const medication = {
            id: Date.now(),
            name: name.trim(),
            time: time,
            dosage: dosage.trim(),
            frequency: frequency || 'daily',
            notes: notes || '',
            status: 'active',
            lastTaken: null,
            createdAt: new Date().toISOString()
        };
        
        if (!medications[userId]) {
            medications[userId] = [];
        }
        
        medications[userId].push(medication);
        
        // Set up automatic reminder checking
        scheduleMedicationReminder(userId, medication);
        
        console.log(`💊 Medication added: User ${req.session.username} - ${name} at ${time}`);
        
        res.json({ 
            success: true, 
            data: medication,
            message: 'Medication reminder added successfully'
        });
    } catch (error) {
        console.error('Medication addition error:', error);
        res.status(500).json({ 
            success: false, 
            message: 'Failed to add medication' 
        });
    }
});

app.get('/api/medications', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const userMeds = medications[userId] || [];
        res.json(userMeds);
    } catch (error) {
        console.error('Medications retrieval error:', error);
        res.json([]);
    }
});

app.delete('/api/medications/:id', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const medId = parseInt(req.params.id);
        
        if (medications[userId]) {
            medications[userId] = medications[userId].filter(m => m.id !== medId);
            console.log(`🗑️ Medication deleted by user ${req.session.username}`);
            return res.json({ 
                success: true,
                message: 'Medication deleted successfully'
            });
        }
        
        res.status(404).json({ 
            success: false, 
            message: 'Medication not found' 
        });
    } catch (error) {
        console.error('Medication deletion error:', error);
        res.status(500).json({ 
            success: false, 
            message: 'Failed to delete medication' 
        });
    }
});

// Mark medication as taken
app.post('/api/medications/:id/taken', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const medId = parseInt(req.params.id, 10);
        const userMeds = medications[userId] || [];

        const med = userMeds.find(m => m.id === medId);
        if (!med) {
            return res.status(404).json({
                success: false,
                message: 'Medication not found'
            });
        }

        med.lastTaken = new Date().toISOString();
        // Optionally track a taken log or adjust scheduling here

        console.log(`✅ Medication marked as taken: User ${req.session.username} - ${med.name} (id=${med.id})`);

        res.json({
            success: true,
            data: med,
            message: 'Medication marked as taken'
        });
    } catch (error) {
        console.error('Error marking medication as taken:', error);
        res.status(500).json({
            success: false,
            message: 'Failed to mark medication as taken'
        });
    }
});

// ============ EMERGENCY CONTACTS ROUTES ============
app.get('/api/emergency-contacts', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const contacts = emergencyContacts[userId] || [];
        res.json(contacts);
    } catch (error) {
        res.json([]);
    }
});

app.post('/api/emergency-contacts', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const { name, phone, relation } = req.body;

        if (!name || !phone) {
            return res.status(400).json({ 
                success: false, 
                message: 'Name and phone are required' 
            });
        }

        const contact = {
            id: Date.now(),
            name: name.trim(),
            phone: phone.trim(),
            relation: relation || 'Other'
        };

        if (!emergencyContacts[userId]) {
            emergencyContacts[userId] = [];
        }

        emergencyContacts[userId].push(contact);

        res.json({ 
            success: true, 
            data: contact,
            message: 'Emergency contact added successfully'
        });
    } catch (error) {
        res.status(500).json({ 
            success: false, 
            message: 'Failed to add emergency contact' 
        });
    }
});

app.delete('/api/emergency-contacts/:id', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const contactId = parseInt(req.params.id);
        
        if (emergencyContacts[userId]) {
            emergencyContacts[userId] = emergencyContacts[userId].filter(c => c.id !== contactId);
            return res.json({ success: true });
        }
        
        res.status(404).json({ success: false });
    } catch (error) {
        res.status(500).json({ success: false });
    }
});

// ============ PROFILE ROUTES ============
app.get('/api/profile', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const user = users.find(u => u.id === userId);
        const profile = userProfiles[userId] || {};

        res.json({
            success: true,
            profile: {
                ...user,
                ...profile
            }
        });
    } catch (error) {
        res.status(500).json({ success: false });
    }
});

app.put('/api/profile', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const { fullName, email, phone, age } = req.body;

        const user = users.find(u => u.id === userId);
        if (user) {
            if (fullName) user.fullName = fullName;
            if (email) user.email = email;
        }

        userProfiles[userId] = {
            ...userProfiles[userId],
            phone: phone || '',
            age: age || null
        };

        res.json({ 
            success: true,
            message: 'Profile updated successfully'
        });
    } catch (error) {
        res.status(500).json({ 
            success: false,
            message: 'Failed to update profile'
        });
    }
});

// ============ NOTIFICATION SETTINGS ============
app.get('/api/notifications/settings', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const settings = notificationSettings[userId] || {
            email: true,
            sms: true,
            emergency: true
        };
        res.json(settings);
    } catch (error) {
        res.json({ email: true, sms: true, emergency: true });
    }
});

app.put('/api/notifications/settings', requireAuth, (req, res) => {
    try {
        const userId = req.session.userId;
        const { email, sms, emergency } = req.body;

        notificationSettings[userId] = {
            email: email !== false,
            sms: sms !== false,
            emergency: emergency !== false
        };

        res.json({ 
            success: true,
            message: 'Notification settings updated'
        });
    } catch (error) {
        res.status(500).json({ success: false });
    }
});

// ============ HELPER FUNCTIONS ============
function calculateStressScore(hr, spo2, stress) {
    let score = 0;
    
    if (hr < 60) {
        score += 20;
    } else if (hr > 100) {
        score += (hr - 100) * 0.5;
    }
    
    if (spo2 < 95) {
        score += (95 - spo2) * 2;
    }
    
    score += stress * 10;
    
    return Math.min(Math.round(score), 100);
}

function checkEmergencyConditions(userId, vitals) {
    const { heartRate, spo2, stressLevel } = vitals;
    const alerts = [];
    
    // Critical conditions
    if (spo2 < 90) {
        alerts.push({
            level: 'CRITICAL',
            message: `CRITICAL: Very low oxygen level (${spo2}%) - Immediate medical attention required!`,
            timestamp: new Date().toISOString()
        });
    }
    
    if (heartRate > 150 || heartRate < 40) {
        alerts.push({
            level: 'CRITICAL',
            message: `CRITICAL: Abnormal heart rate (${heartRate} bpm) - Seek medical help!`,
            timestamp: new Date().toISOString()
        });
    }
    
    // Warning conditions
    if (spo2 >= 90 && spo2 < 95) {
        alerts.push({
            level: 'WARNING',
            message: `WARNING: Low oxygen level (${spo2}%) - Monitor closely`,
            timestamp: new Date().toISOString()
        });
    }
    
    if ((heartRate > 120 && heartRate <= 150) || (heartRate >= 40 && heartRate < 50)) {
        alerts.push({
            level: 'WARNING',
            message: `WARNING: Elevated heart rate (${heartRate} bpm) - Rest and monitor`,
            timestamp: new Date().toISOString()
        });
    }
    
    if (stressLevel > 8) {
        alerts.push({
            level: 'WARNING',
            message: `WARNING: Very high stress level (${stressLevel}/10) - Take immediate steps to relax`,
            timestamp: new Date().toISOString()
        });
    }
    
    if (alerts.length > 0) {
        sendEmergencyAlerts(userId, alerts);
    }
}

function sendEmergencyAlerts(userId, alerts) {
    const settings = notificationSettings[userId];
    const contacts = emergencyContacts[userId] || [];
    const user = users.find(u => u.id === userId);
    
    if (!settings || !settings.emergency) {
        return;
    }
    
    console.log('\n🚨 EMERGENCY ALERT 🚨');
    console.log(`User: ${user.username}`);
    alerts.forEach(alert => {
        console.log(`[${alert.level}] ${alert.message}`);
    });
    
    // In a real application, this would send actual emails/SMS
    if (settings.email) {
        console.log(`📧 Email alert would be sent to: ${user.email}`);
    }
    
    if (settings.sms && contacts.length > 0) {
        console.log(`📱 SMS alerts would be sent to emergency contacts:`);
        contacts.forEach(contact => {
            console.log(`   - ${contact.name}: ${contact.phone}`);
        });
    }
    
    console.log('─'.repeat(60) + '\n');
}

// ===== ADD: load .env for SMTP creds and nodemailer setup =====
const dotenv = require('dotenv');
dotenv.config({ path: path.join(__dirname, '..', '.env') });

const nodemailer = require('nodemailer');

const SMTP_HOST = process.env.SMTP_SERVER || 'smtp.gmail.com';
const SMTP_PORT = parseInt(process.env.SMTP_PORT || '587', 10);
const SMTP_USER = process.env.SMTP_USERNAME;
const SMTP_PASS = process.env.SMTP_PASSWORD;
const FROM_EMAIL = process.env.FROM_EMAIL || SMTP_USER || 'no-reply@vitalsense.local';

let transporter = null;
if (SMTP_USER && SMTP_PASS) {
    transporter = nodemailer.createTransport({
        host: SMTP_HOST,
        port: SMTP_PORT,
        secure: SMTP_PORT === 465, // true for 465, false for other ports
        auth: {
            user: SMTP_USER,
            pass: SMTP_PASS
        }
    });
} else {
    console.warn('⚠️ SMTP credentials not configured. Email sending will be skipped.');
}
// ===== end add =====

function scheduleMedicationReminder(userId, medication) {
    // Clear existing timer for this medication if any
    if (!medicationAlerts[userId]) medicationAlerts[userId] = {};
    if (medicationAlerts[userId][medication.id]) {
        clearTimeout(medicationAlerts[userId][medication.id].timer);
        clearInterval(medicationAlerts[userId][medication.id].interval);
    }

    const now = new Date();
    const [hh, mm] = (medication.time || '00:00').split(':').map(n => parseInt(n, 10));
    const next = new Date(now.getFullYear(), now.getMonth(), now.getDate(), hh || 0, mm || 0, 0, 0);

    if (next <= now) {
        // time already passed today -> schedule for tomorrow
        next.setDate(next.getDate() + 1);
    }

    const delay = next - now;

    const timer = setTimeout(async () => {
        // send now
        await sendMedicationReminder(userId, medication);

        // set daily interval from this point
        const interval = setInterval(() => {
            sendMedicationReminder(userId, medication);
        }, 24 * 60 * 60 * 1000);

        // store interval reference
        medicationAlerts[userId][medication.id] = { timer: null, interval };
    }, delay);

    // store initial timer
    medicationAlerts[userId][medication.id] = { timer, interval: null };

    console.log(`⏰ Medication reminder scheduled for ${medication.name} at ${medication.time} (next in ${Math.round(delay/1000)}s)`);
}

/* sendMedicationReminder(userId, medication)
   - sends an email to the user's registered email if email notifications are enabled
*/
async function sendMedicationReminder(userId, medication) {
    try {
        const settings = notificationSettings[userId] || { email: true, sms: false };
        const user = users.find(u => u.id === userId);
        if (!user) {
            console.warn('sendMedicationReminder: user not found', userId);
            return;
        }

        console.log('\n💊 MEDICATION REMINDER 💊');
        console.log(`User: ${user.username} <${user.email}>`);
        console.log(`Medication: ${medication.name}`);
        console.log(`Dosage: ${medication.dosage}`);
        console.log(`Time: ${medication.time}`);

        if (settings.email && transporter) {
            const subject = `Medication reminder: ${medication.name}`;
            const text = `Hello ${user.fullName || user.username},\n\nThis is a reminder to take your medication:\n\n• ${medication.name}\n• Dosage: ${medication.dosage}\n• Scheduled time: ${medication.time}\n\nIf you've already taken it, you can mark it in the app.\n\n— Vital Sense`;
            const html = `<p>Hello ${user.fullName || user.username},</p>
                          <p>This is a reminder to take your medication:</p>
                          <ul>
                            <li><strong>${medication.name}</strong></li>
                            <li>Dosage: ${medication.dosage}</li>
                            <li>Scheduled time: ${medication.time}</li>
                          </ul>
                          <p>If you've already taken it, you can mark it in the app.</p>
                          <p>— Vital Sense</p>`;

            try {
                const info = await transporter.sendMail({
                    from: FROM_EMAIL,
                    to: user.email,
                    subject,
                    text,
                    html
                });
                console.log(`📧 Email sent to ${user.email} (messageId=${info.messageId})`);
            } catch (err) {
                console.error('❌ Failed to send medication email:', err);
            }
        } else if (settings.email && !transporter) {
            console.warn('Email enabled for user but SMTP transporter not configured. Skipping send.');
        }

        // SMS simulation (kept as before)
        if (settings.sms) {
            const contacts = emergencyContacts[userId] || [];
            if (contacts.length > 0) {
                console.log(`📱 SMS would be sent to ${contacts.map(c => c.phone).join(', ')}`);
            } else {
                console.log('📱 No emergency contacts to send SMS to.');
            }
        }

        console.log('─'.repeat(60) + '\n');
    } catch (error) {
        console.error('sendMedicationReminder error:', error);
    }
}

// ===== Replace previous middleware with a safer check BEFORE express.static =====
app.use((req, res, next) => {
    const requested = req.path || '';
    const isRoot = requested === '/';
    const isIndexHtml = requested.endsWith('/index.html') || requested === '/index.html';
    const isApi = requested.startsWith('/api/');
    const isStaticAsset = requested.startsWith('/assets/') || requested.startsWith('/static/') || requested.match(/\.(js|css|png|jpg|jpeg|svg|ico)$/i);

    // Don't interfere with API or static asset requests
    if (isApi || isStaticAsset) return next();

    // Detect AJAX/fetch requests or clients expecting JSON
    const isAjax = req.xhr || req.headers['x-requested-with'] === 'XMLHttpRequest' ||
                   (req.headers['accept'] && req.headers['accept'].includes('application/json'));

    // Allow command-line clients like curl through (common UA contains "curl")
    const ua = (req.headers['user-agent'] || '').toLowerCase();
    const isCurl = ua.includes('curl') || ua.includes('wget') || ua.includes('httpie');

    // Only redirect true browser navigations that prefer HTML and are not AJAX/curl
    const wantsHtml = req.headers['accept'] && req.headers['accept'].includes('text/html');

    if ((isRoot || isIndexHtml) && !req.session.userId && wantsHtml && !isAjax && !isCurl) {
        return res.redirect('/auth.html');
    }
    next();
});
// ===== end middleware =====

// ============ SERVE HTML FILES ============
app.use(express.static(path.join(__dirname, 'static')));

app.get('/auth.html', (req, res) => {
    res.sendFile(path.join(__dirname, 'static', 'auth.html'));
});

app.get('/', (req, res) => {
    if (!req.session.userId) {
        return res.redirect('/auth.html');
    }
    res.sendFile(path.join(__dirname, 'static', 'index.html'));
});

// ============ ERROR HANDLING ============
app.use((err, req, res, next) => {
    console.error('Server error:', err);
    res.status(500).json({ 
        success: false, 
        message: 'Internal server error' 
    });
});

// ============ START SERVER ============
app.listen(PORT, () => {
    console.log(`
╔════════════════════════════════════════════════════════════════╗
║                                                                ║
║       💓 VITAL SENSE - ENHANCED HEALTH MONITORING 💓           ║
║                                                                ║
║  Server Status: ✅ RUNNING                                     ║
║  Port: ${PORT}                                                   ║
║  URL: http://localhost:${PORT}                                   ║
║                                                                ║
║  🔐 Authentication: ENABLED                                    ║
║  🔑 Login/Register: http://localhost:${PORT}/auth.html          ║
║  📊 Dashboard: http://localhost:${PORT}/                        ║
║                                                                ║
║  ✨ ENHANCED FEATURES:                                         ║
║     ✅ User Registration & Secure Login                        ║
║     ✅ Real-time Vitals Monitoring                             ║
║     ✅ AI-Powered Wellness Recommendations                     ║
║     ✅ Personalized Diet & Exercise Tips                       ║
║     ✅ Advanced Medicine Reminder System                       ║
║     ✅ Automatic Email/SMS Alerts (Simulated)                  ║
║     ✅ Emergency Alert System                                  ║
║     ✅ Emergency Contact Management                            ║
║     ✅ Interactive Charts & Trends                             ║
║     ✅ Health Analytics Dashboard                              ║
║     ✅ Profile & Settings Management                           ║
║     ✅ Multi-Page Navigation                                   ║
║                                                                ║
║  🚨 EMERGENCY FEATURES:                                        ║
║     • Auto-detection of critical vitals                        ║
║     • Instant notifications to emergency contacts              ║
║     • Medication reminder system                               ║
║     • Missed dose tracking                                     ║
║                                                                ║
║  📝 GETTING STARTED:                                           ║
║     1. Open http://localhost:${PORT}/auth.html                  ║
║     2. Register a new account                                  ║
║     3. Login with your credentials                             ║
║     4. Start tracking your health!                             ║
║                                                                ║
╚════════════════════════════════════════════════════════════════╝
    `);
    console.log('🚀 Server ready! Press Ctrl+C to stop\n');
});

process.on('SIGINT', () => {
    console.log('\n\n⏹️  Shutting down Vital Sense server...');
    console.log('👋 Goodbye!\n');
    process.exit(0);
});