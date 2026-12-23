// ==================== Контроль длины сообщения ====================
// ==================== КОНТРОЛЬ ДЛИНЫ СООБЩЕНИЯ ====================
function initMessageLengthCounter() {
    const input = document.getElementById('msg-input');
    if (!input) return;
    
    let counterDiv = document.querySelector('.message-length-counter');
    if (!counterDiv) {
        counterDiv = document.createElement('div');
        counterDiv.className = 'message-length-counter';
        counterDiv.style.cssText = 'font-size: 11px; text-align: right; margin-top: 4px; padding: 0 4px;';
        
        const inputRow = document.querySelector('.input-row');
        if (inputRow && inputRow.parentNode) {
            inputRow.parentNode.insertBefore(counterDiv, inputRow.nextSibling);
        }
    }
    
    const updateCounter = () => {
        const len = utf8ByteLength(input.value);
        let color = '#6b7280';
        if (len > MAX_MESSAGE_LENGTH) {
            color = '#f87171';
            input.style.borderColor = '#f87171';
            input.style.background = 'rgba(248, 113, 113, 0.05)';
        } else if (len > MAX_MESSAGE_LENGTH * 0.8) {
            color = '#fbbf24';
            input.style.borderColor = '#fbbf24';
            input.style.background = 'rgba(251, 191, 36, 0.05)';
        } else {
            color = '#4ade80';
            input.style.borderColor = '#262d3a';
            input.style.background = '#1a2030';
        }
        
        counterDiv.innerHTML = `<span style="color: ${color}">${len}</span> / ${MAX_MESSAGE_LENGTH} байт`;
        
        if (len > MAX_MESSAGE_LENGTH) {
            counterDiv.innerHTML += ' <span style="color: #f87171;">⚠️ превышен лимит</span>';
        }
    };
    
    input.addEventListener('input', updateCounter);
    updateCounter();
}

