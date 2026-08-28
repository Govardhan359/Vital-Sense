// Simple frontend for the multilingual wellness chatbot
// Expose an initializer so the widget can be injected dynamically.
window.initWellnessChat = function initWellnessChat(){
  try{
    if(window._wellnessChatInitialized) return;

    const chatInput = document.getElementById('chatInput');
    const sendBtn = document.getElementById('sendChat');
    const historyEl = document.getElementById('chatHistory');
    const targetLangEl = document.getElementById('targetLang');
    const clearBtn = document.getElementById('clearChat');

    if(!chatInput || !sendBtn || !historyEl) return false;

    function appendMessage(role, text){
      const wrapper = document.createElement('div');
      wrapper.style.margin = '8px 0';
      wrapper.style.padding = '8px';
      wrapper.style.borderRadius = '6px';
      wrapper.style.maxWidth = '90%';
      wrapper.style.whiteSpace = 'pre-wrap';
      if(role === 'user'){
        wrapper.style.background = '#0F2A3A';
        wrapper.style.alignSelf = 'flex-end';
        wrapper.style.color = '#E0F7FF';
        wrapper.style.marginLeft = 'auto';
      } else {
        wrapper.style.background = '#081424';
        wrapper.style.color = '#E0E0E0';
      }
      wrapper.textContent = text;
      historyEl.appendChild(wrapper);
      historyEl.scrollTop = historyEl.scrollHeight;
    }

    async function sendMessage(){
      const text = chatInput.value.trim();
      if(!text) return;
      appendMessage('user', text);
      chatInput.value = '';

      const payload = { message: text };
      const lang = targetLangEl ? targetLangEl.value : '';
      if(lang) payload.target_lang = lang;

      appendMessage('assistant', '…thinking…');
      try{
        const resp = await fetch('/api/chat', {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const data = await resp.json();
        if(historyEl.lastChild) historyEl.removeChild(historyEl.lastChild);

        if(resp.ok && data && data.reply){
          appendMessage('assistant', data.reply);
        } else {
          appendMessage('assistant', data.error || 'Failed to get a response from the assistant.');
        }
      } catch(err){
        if(historyEl.lastChild) historyEl.removeChild(historyEl.lastChild);
        appendMessage('assistant', 'Network error: ' + (err.message || err));
      }
    }

    sendBtn.addEventListener('click', sendMessage);
    chatInput.addEventListener('keydown', (e)=>{ if(e.key === 'Enter' && !e.shiftKey){ e.preventDefault(); sendMessage(); } });
    if(clearBtn) clearBtn.addEventListener('click', ()=>{ historyEl.innerHTML = 'Start a conversation about wellness...'; });

    window._wellnessChatInitialized = true;
    return true;
  }catch(e){
    console.error('initWellnessChat error', e);
    return false;
  }
};

// Auto-initialize on full page load for static test page
document.addEventListener('DOMContentLoaded', ()=>{ try{ window.initWellnessChat(); }catch(e){} });
