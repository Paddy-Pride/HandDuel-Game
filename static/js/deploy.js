(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const TOKEN_KEY = 'handduel_token';
  const LEGACY_GAME_KEY = 'handduel-state-v3';
  let token = localStorage.getItem(TOKEN_KEY);
  let authMode = 'login';
  let dashboard = null;
  let activeGuess = null;
  let polling = null;
  let lastHandledResult = sessionStorage.getItem('handduel_last_result') || '';
  // Keep challenge submission independent from Game.state.busy, which is also
  // used by hand-selection and match animations. A stale animation lock must
  // never silently swallow a valid Post Challenge click.
  let postingChallenge = false;

  const api = async (path, body = null, method = 'GET') => {
    const headers = { 'Content-Type': 'application/json' };
    if (token) headers.Authorization = `Bearer ${token}`;
    const response = await fetch(`/api${path}`, {
      method, headers,
      ...(body !== null ? { body: JSON.stringify(body) } : {})
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401) forceSignIn();
      throw new Error(data.error || 'Request failed. Please try again.');
    }
    return data;
  };
  window.HandDuelAPI = { api, get token() { return token; }, get dashboard() { return dashboard; } };

  function setMessage(id, text, bad = false) {
    const el = $(id); if (!el) return;
    el.textContent = text || '';
    el.classList.toggle('is-error', !!bad);
    el.classList.toggle('is-success', !!text && !bad);
  }
  function showGate() {
    $('account-gate').hidden = false;
    $('friend-hub').hidden = true;
    document.querySelectorAll('.screen').forEach(s => s.classList.remove('active'));
  }
  function showGame() {
    $('account-gate').hidden = true;
    if (window.HANDDUEL_USER) {
      $('signed-in-name').textContent = window.HANDDUEL_USER.username;
      const name = $('player-name-display');
      if (name) name.textContent = window.HANDDUEL_USER.username;
    }
    if (typeof Game !== 'undefined') {
      Game.state.playerName = window.HANDDUEL_USER?.username || 'Player';
      Game.renderHome();
      if (!document.querySelector('.screen.active')) Game.showScreen('home');
    }
  }
  function forceSignIn() {
    token = null;
    localStorage.removeItem(TOKEN_KEY);
    window.HANDDUEL_USER = null;
    if (polling) clearInterval(polling);
    showGate();
    setAuthMode('login');
    setMessage('auth-message', 'Your session expired. Please sign in again.', true);
  }
  function setAuthMode(mode) {
    authMode = mode;
    $('auth-heading').textContent = mode === 'register' ? 'Create your account' : 'Welcome back';
    $('auth-username').hidden = mode !== 'register';
    $('auth-username').required = mode === 'register';
    $('auth-password').autocomplete = mode === 'register' ? 'new-password' : 'current-password';
    $('auth-submit').textContent = mode === 'register' ? 'Create account' : 'Sign in';
    $('auth-switch-label').textContent = mode === 'register' ? 'Already registered?' : 'New to HandDuel?';
    $('auth-switch').textContent = mode === 'register' ? 'Sign in' : 'Create account';
    setMessage('auth-message', '');
    $('auth-form').hidden = false;
    $('reset-form').hidden = true;
    $('auth-extra-actions').hidden = mode !== 'login';
  }

  $('auth-switch').addEventListener('click', () => setAuthMode(authMode === 'register' ? 'login' : 'register'));
  $('forgot-password-link').addEventListener('click', async () => {
    const email = $('auth-email').value.trim();
    if (!email) { $('auth-email').focus(); setMessage('auth-message', 'Enter your account email first.', true); return; }
    const button = $('forgot-password-link'); button.disabled = true;
    try {
      const result = await api('/auth/forgot-password', { email }, 'POST');
      setMessage('auth-message', result.message);
    } catch (error) { setMessage('auth-message', error.message, true); }
    finally { button.disabled = false; }
  });
  $('reset-cancel').addEventListener('click', () => { $('reset-form').hidden = true; $('auth-form').hidden = false; setAuthMode('login'); });
  $('reset-form').addEventListener('submit', async event => {
    event.preventDefault();
    const tokenFromLink = new URLSearchParams(location.search).get('reset');
    const password = $('reset-password').value;
    $('reset-submit').disabled = true;
    try {
      const result = await api('/auth/reset-password', { token: tokenFromLink, password }, 'POST');
      history.replaceState({}, '', location.pathname);
      $('reset-form').reset();
      $('reset-form').hidden = true; $('auth-form').hidden = false; setAuthMode('login');
      setMessage('auth-message', result.message);
    } catch (error) { setMessage('auth-message', error.message, true); }
    finally { $('reset-submit').disabled = false; }
  });
  $('auth-form').addEventListener('submit', async event => {
    event.preventDefault();
    const payload = { email: $('auth-email').value.trim(), password: $('auth-password').value };
    if (authMode === 'register') payload.username = $('auth-username').value.trim();
    $('auth-submit').disabled = true;
    try {
      const result = await api(authMode === 'register' ? '/auth/register' : '/auth/login', payload, 'POST');
      token = result.token;
      localStorage.setItem(TOKEN_KEY, token);
      window.HANDDUEL_USER = result.user;
      $('auth-form').reset();
      if (authMode === 'register') toast(result.email_sent ? 'Account created. Check your inbox to verify your email.' : 'Account created, but verification email could not be sent yet. You can resend it from Settings.');
      setMessage('auth-message', '');
      showGame();
      await refreshDashboard(true);
      startPolling();
    } catch (error) { setMessage('auth-message', error.message, true); }
    finally { $('auth-submit').disabled = false; }
  });

  async function signOut() {
    try { if (token) await api('/logout', {}, 'POST'); } catch (_) {}
    token = null;
    dashboard = null;
    activeGuess = null;
    localStorage.removeItem(TOKEN_KEY);
    window.HANDDUEL_USER = null;
    if (polling) clearInterval(polling);
    polling = null;
    $('friend-hub').hidden = true;
    showGate();
    setAuthMode('login');
    setMessage('auth-message', 'You have signed out.');
  }
  $('logout-btn').addEventListener('click', signOut);
  $('account-signout-bottom').addEventListener('click', signOut);
  $('account-open').addEventListener('click', () => {
    $('friend-hub').hidden = false;
    $('join-code').focus();
  });
  $('friend-hub-open').addEventListener('click', () => { $('friend-hub').hidden = false; });
  $('hub-close').addEventListener('click', () => { $('friend-hub').hidden = true; });
  $('friend-hub').addEventListener('click', e => { if (e.target.id === 'friend-hub') $('friend-hub').hidden = true; });

  $('join-room-btn').addEventListener('click', async () => {
    const code = $('join-code').value.trim().toUpperCase().replace(/[^A-Z0-9]/g, '');
    if (code.length !== 6) { setMessage('room-status', 'Enter the six-character invite code.', true); return; }
    $('join-room-btn').disabled = true;
    try {
      const result = await api(`/challenges/code/${encodeURIComponent(code)}`, null, 'GET');
      $('friend-hub').hidden = true;
      Game.startGuess(result.challenge);
    } catch (error) { setMessage('room-status', error.message, true); }
    finally { $('join-room-btn').disabled = false; }
  });
  $('join-code').addEventListener('input', e => { e.target.value = e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 6); });

  function applyDashboard(data, quiet = true) {
    dashboard = data;
    window.HANDDUEL_USER = data.user;
    if (typeof Game !== 'undefined') {
      Game.state.coins = data.user.balance;
      Game.state.playerName = data.user.username;
      Game.state.wins = data.stats.wins;
      Game.state.losses = data.stats.losses;
      Game.state.dailyClaimDate = data.daily_claimed ? 'claimed' : null;
      Game.renderHome();
    }
    handleNewResults(data.history || []);
    if (!quiet) setMessage('room-status', '');
  }
  let dashboardRefreshPromise = null;
  function refreshDashboard(quiet = false, forceFresh = false) {
    if (!token) return Promise.resolve();
    // Do not let an older in-flight snapshot overwrite a newer challenge action.
    if (dashboardRefreshPromise) {
      if (!forceFresh) return dashboardRefreshPromise;
      return dashboardRefreshPromise.catch(() => {}).then(() => refreshDashboard(quiet, false));
    }
    dashboardRefreshPromise = (async () => {
      try {
        const data = await api('/dashboard', null, 'GET');
        applyDashboard(data, quiet);
      } catch (error) { if (!quiet) console.warn(error); }
    })().finally(() => { dashboardRefreshPromise = null; });
    return dashboardRefreshPromise;
  }
  // A settled match must release both players from the active-match lock,
  // even if an older dashboard snapshot is still in memory.
  function releaseSettledChallenge(challengeId, balance) {
    if (dashboard) {
      dashboard.active_challenges = (dashboard.active_challenges || [])
        .filter(item => String(item.id) !== String(challengeId));
      if (dashboard.user && Number.isFinite(Number(balance))) dashboard.user.balance = Number(balance);
    }
    if (window.HANDDUEL_USER && Number.isFinite(Number(balance))) {
      window.HANDDUEL_USER.balance = Number(balance);
    }
    if (typeof Game !== 'undefined') {
      Game.state.busy = false;
      Game.state.myActiveDuelId = null;
      Game.state.myDuelRole = null;
      Game.state.coins = Number.isFinite(Number(balance)) ? Number(balance) : Game.state.coins;
      Game.renderHome();
    }
  }

  function handleNewResults(history) {
    const latest = history.find(item => item.status === 'settled' && item.result && item.is_creator);
    if (!latest || latest.id === lastHandledResult) return;
    releaseSettledChallenge(latest.id, dashboard?.user?.balance);
    // The accepting player sees the reveal immediately; poll for the creator's result.
    if (latest.is_creator) {
      lastHandledResult = latest.id;
      sessionStorage.setItem('handduel_last_result', latest.id);
      const result = {
        id: latest.id, stake: latest.stake, commitment: latest.commitment,
        hand: latest.result.hand, salt: latest.result.salt, guess: latest.result.guess,
        winner_id: latest.result.winner_id, verified: latest.result.verified,
        opponentName: latest.opponent?.username || latest.opponent_name || 'Opponent'
      };
      Game.runReveal(result, 'creator');
    }
  }
  function startPolling() {
    if (polling) clearInterval(polling);
    // While this player has an active challenge, check frequently so the
    // creator sees settlement and can play again without a manual reload.
    // Return to a lighter interval once no active match remains.
    let idlePollTicks = 0;
    polling = setInterval(() => {
      if (document.hidden || !token) return;
      const hasActiveChallenge = (dashboard?.active_challenges || []).length > 0;
      if (!hasActiveChallenge && ++idlePollTicks < 4) return;
      idlePollTicks = 0;
      refreshDashboard(true, hasActiveChallenge);
    }, 2500);
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && token) refreshDashboard(true);
  });
  window.addEventListener('online', () => {
    if (token) refreshDashboard(true);
  });

  // The original prototype's browser-only balances, bot opponents and simulated Server
  // are deliberately bypassed. The authenticated API is the source of truth.
  if (typeof Game !== 'undefined') {
    Game.load = function () {
      localStorage.removeItem(LEGACY_GAME_KEY); // discard old demo coins/history, never migrate them into accounts
      this.state.coins = window.HANDDUEL_USER?.balance ?? 10000;
      this.state.wins = dashboard?.stats?.wins || 0; this.state.losses = dashboard?.stats?.losses || 0; this.state.streak = 0;
      this.state.history = []; this.state.dailyClaimDate = null;
      this.state.playerName = window.HANDDUEL_USER?.username || 'Player';
      this.state.soundEnabled = localStorage.getItem('handduel_sound') !== 'off';
      this.state.myActiveDuelId = null; this.state.myDuelRole = null;
      this.state.selectedStake = 500; this.state.selectedHand = null;
      this.state.guessSelection = null; this.state.busy = false;
    };
    Game.save = function () { localStorage.setItem('handduel_sound', this.state.soundEnabled ? 'on' : 'off'); };
    Game.ensureLobby = function () {};
    Game.reset = function () {
      localStorage.removeItem(LEGACY_GAME_KEY);
      toast('Old demo data removed. Your account balance and match history are unchanged.');
    };
    Game.renderHome = function () {
      this.refreshBalances();
      const user = window.HANDDUEL_USER;
      if (!user) return;
      this.state.playerName = user.username;
      $('player-name-display').textContent = user.username;
      $('signed-in-name').textContent = user.username;
      if ($('player-email-input')) $('player-email-input').value = user.email || '';
      if ($('email-verification-status')) $('email-verification-status').textContent = user.email_verified ? 'Verified' : 'Not verified yet';
      if ($('resend-verification')) $('resend-verification').textContent = user.email_verified ? 'Verified' : 'Resend link';
      if ($('resend-verification')) $('resend-verification').disabled = !!user.email_verified;
      const stats = dashboard?.stats || { wins: 0, losses: 0, win_rate: null };
      $('stat-wins').textContent = stats.wins;
      $('stat-losses').textContent = stats.losses;
      $('stat-rate').textContent = stats.win_rate == null ? '—' : `${stats.win_rate}%`;
      const dailyCard = document.querySelector('.daily-card');
      const rewardAlreadyClaimed = !!dashboard?.daily_claimed;
      if (dailyCard) dailyCard.hidden = rewardAlreadyClaimed;
      const homeContent = document.querySelector('#screen-home .content');
      if (homeContent) homeContent.classList.toggle('daily-reward-hidden', rewardAlreadyClaimed);
      $('daily-claim').disabled = rewardAlreadyClaimed;
      $('daily-claim').textContent = rewardAlreadyClaimed ? 'Claimed today' : 'Claim +250';
      $('sound-setting').textContent = this.state.soundEnabled ? 'ON' : 'OFF';
      $('sound-setting').setAttribute('aria-pressed', String(this.state.soundEnabled));

      const activeList = $('active-list'); activeList.innerHTML = '';
      const activeItems = dashboard?.active_challenges || [];
      $('active-section').classList.toggle('hidden', !activeItems.length);
      activeItems.forEach(challenge => {
        const own = challenge.is_creator;
        const card = document.createElement('div'); card.className = 'duel-card active-online-card';
        const title = own ? 'Your challenge is live' : `${challenge.creator.username} challenged you`;
        card.innerHTML = `<div class="avatar">${own ? '↗' : escapeHtml(challenge.creator.username.slice(0,1).toUpperCase())}</div>
          <div class="duel-info"><div class="duel-name"><span class="status-dot"></span>${escapeHtml(title)}</div>
          <div class="duel-meta">${own ? `${challenge.visibility === 'private' ? 'Invite-only' : 'Open lobby'} · Code: <b>${escapeHtml(challenge.invite_code || '—')}</b>` : 'Waiting for the challenge to be completed'}</div></div>
          <div class="duel-stake"><div class="coin-dot"></div>${this.formatCoins(challenge.stake)}</div>`;
        if (own) {
          const cancel = document.createElement('button'); cancel.className = 'accept-chip'; cancel.textContent = 'Cancel';
          cancel.addEventListener('click', async e => { e.stopPropagation(); try { await api(`/challenges/${challenge.id}/cancel`, {}, 'POST'); await refreshDashboard(true, true); toast('Challenge cancelled. Stake returned.'); } catch (err) { toast(err.message); } });
          card.appendChild(cancel);
          const copy = document.createElement('button'); copy.className = 'accept-chip'; copy.textContent = 'Copy code';
          copy.addEventListener('click', async e => { e.stopPropagation(); await navigator.clipboard.writeText(challenge.invite_code); toast('Invite code copied.'); });
          card.appendChild(copy);
        }
        activeList.appendChild(card);
      });

      const openList = $('open-list'); openList.innerHTML = '';
      const open = dashboard?.open_challenges || []; $('open-count').textContent = open.length; $('open-view-all').hidden = open.length < 1;
      if (!open.length) openList.innerHTML = '<div class="empty-state compact-empty">No open challenges yet.</div>';
      open.slice(0, 1).forEach(challenge => {
        const name = challenge.creator?.username || 'Player';
        const card = document.createElement('div'); card.className = 'duel-card';
        const canAfford = user.balance >= challenge.stake && !activeItems.length;
        card.innerHTML = `<div class="avatar">${escapeHtml(name.slice(0,1).toUpperCase())}</div>
          <div class="duel-info"><div class="duel-name">${escapeHtml(name)}</div><div class="duel-meta">Live player challenge</div></div>
          <div class="duel-stake"><div class="coin-dot"></div>${this.formatCoins(challenge.stake)}</div>
          <button class="accept-chip" ${canAfford ? '' : 'disabled'}>${canAfford ? 'Solve' : 'Unavailable'}</button>`;
        if (canAfford) card.querySelector('button').addEventListener('click', () => this.startGuess(challenge));
        openList.appendChild(card);
      });

      const createBtn = $('btn-create');
      // Do not permanently lock the button from a possibly stale dashboard snapshot.
      // startCreate performs a fresh server check before opening the create screen.
      if (activeItems.length) { createBtn.disabled = false; createBtn.textContent = 'Check match status'; }
      else if (user.balance < 500) { createBtn.disabled = true; createBtn.textContent = 'Not enough coins'; }
      else { createBtn.disabled = false; createBtn.textContent = 'Create Duel'; }

      const historyList = $('history-list'); historyList.innerHTML = '';
      const history = (dashboard?.history || []).filter(x => x.status === 'settled');
      $('history-count').textContent = history.length;
      $('history-section').classList.toggle('hidden', !history.length); $('history-view-all').hidden = !history.length;
      history.slice(0, 1).forEach(item => {
        const won = item.won;
        const other = (item.is_creator ? item.opponent?.username : item.creator?.username) || item.opponent_name || 'Opponent';
        const card = document.createElement('div'); card.className = 'duel-card';
        card.innerHTML = `<div class="avatar ${won ? 'result-won' : 'result-lost'}">${won ? 'W' : 'L'}</div>
          <div class="duel-info"><div class="duel-name">${won ? 'Won' : 'Lost'} vs ${escapeHtml(other)}</div>
          <div class="duel-meta">${item.result?.guess === item.result?.hand ? 'Correct guess' : 'Wrong guess'}</div></div>
          <div class="duel-stake">${won ? '+' : '-'}${this.formatCoins(item.stake)}</div>`;
        historyList.appendChild(card);
      });
    };
    Game.startCreate = async function () {
      if (!window.HANDDUEL_USER) { showGate(); return; }
      const createBtn = $('btn-create');
      if (createBtn) { createBtn.disabled = true; createBtn.textContent = 'Checking…'; }
      try {
        // Always check the authoritative server state on click. This prevents
        // an old dashboard snapshot from trapping either player until refresh.
        const latest = await api('/dashboard', null, 'GET');
        dashboard = latest;
        window.HANDDUEL_USER = latest.user;
        this.state.coins = latest.user.balance;
        this.state.playerName = latest.user.username;
        if ((latest.active_challenges || []).length) {
          this.renderHome();
          toast('You still have a live challenge. Finish or cancel it first.');
          return;
        }
        if (Number(latest.user.balance) < 500) {
          this.renderHome();
          toast('You need at least 500 virtual coins.');
          return;
        }
        this.renderHome();
        this.state.selectedStake = [500,1000,2000,5000].filter(n => n <= this.state.coins).pop() || 500;
        this.state.selectedHand = null;
        this.state.challengeVisibility = 'public';
        $('visibility-public').classList.add('selected'); $('visibility-private').classList.remove('selected');
        $('visibility-public').setAttribute('aria-pressed', 'true'); $('visibility-private').setAttribute('aria-pressed', 'false');
        this.renderStakeSelector(); this.renderCreateHands(); this.showScreen('create');
        $('btn-post').disabled = true; $('btn-post').textContent = 'Post Challenge';
        $('create-instruction').textContent = 'Tap a hand to hide the paper. Your opponent will not see your choice.';
      } catch (error) {
        toast('Could not verify your match status. Please try again.');
      } finally {
        if (createBtn) { createBtn.disabled = false; this.renderHome(); }
      }
    };
    Game.postChallenge = async function () {
      if (!this.state.selectedHand || postingChallenge) return;
      postingChallenge = true;
      const submittedAt = Math.floor(Date.now() / 1000);
      const stake = Number(this.state.selectedStake);
      this.state.busy = true;
      $('btn-post').disabled = true;
      $('btn-post').textContent = 'Posting challenge…';

      const showCreatedChallenge = challenge => {
        if (!challenge || !challenge.id) {
          throw new Error('The server accepted the post but returned no challenge details. Your balance and match are being checked.');
        }
        if (!dashboard) dashboard = {
          active_challenges: [], open_challenges: [], history: [],
          stats: { wins: 0, losses: 0, win_rate: null },
          daily_claimed: false, user: window.HANDDUEL_USER
        };
        dashboard.active_challenges = (dashboard.active_challenges || [])
          .filter(item => String(item.id) !== String(challenge.id));
        dashboard.active_challenges.unshift(challenge);
        const confirmedBalance = Number(challenge.balance ?? window.HANDDUEL_USER?.balance);
        if (dashboard.user && Number.isFinite(confirmedBalance)) dashboard.user.balance = confirmedBalance;
        if (window.HANDDUEL_USER && Number.isFinite(confirmedBalance)) {
          window.HANDDUEL_USER.balance = confirmedBalance;
        }
        this.state.busy = false;
        // Navigate first: a rendering problem must never hide a confirmed server post.
        this.showScreen('home');
        $('friend-hub').hidden = false;
        try { this.renderHome(); }
        catch (renderError) { console.error('Challenge was created; home refresh failed:', renderError); }
        const confirmation = `Challenge created successfully. Share invite code ${challenge.invite_code || 'shown in Active Challenges'} with your friend.`;
        setMessage('room-status', confirmation);
        toast('Challenge posted successfully.');
      };

      try {
        const result = await api('/challenges', {
          stake, hand: this.state.selectedHand,
          visibility: this.state.challengeVisibility || 'public'
        }, 'POST');

        // The successful POST response is the source of truth. Show its exact
        // challenge immediately; do not make the player wait on a second request.
        result.challenge.balance = result.balance;
        showCreatedChallenge(result.challenge);
        // Reconcile balances/history in the background. A slow dashboard read
        // must never turn a successful post into an apparent failure.
        refreshDashboard(true, true);
      } catch (error) {
        // A network can fail after the server commits. Only recover this attempt
        // when a newly-created challenge matches its timestamp and stake.
        let recovered = false;
        try {
          const latest = await api('/dashboard', null, 'GET');
          const created = (latest.active_challenges || []).find(item =>
            item.is_creator &&
            Number(item.stake) === stake &&
            Number(item.created_at) >= submittedAt - 10
          );
          if (created) {
            dashboard = latest;
            window.HANDDUEL_USER = latest.user;
            created.balance = latest.user.balance;
            showCreatedChallenge(created);
            recovered = true;
          } else {
            applyDashboard(latest, true);
          }
        } catch (recoveryError) {
          console.warn('Could not reconcile challenge submission:', recoveryError);
        }
        if (!recovered) {
          this.state.busy = false;
          toast(error.message || 'Challenge was not posted. Please try again.');
          $('btn-post').disabled = false;
          this.updatePostButton();
        }
      } finally {
        this.state.busy = false;
        postingChallenge = false;
      }
    };
    Game.startGuess = function (challenge) {
      if (this.state.busy) return;
      if (typeof challenge === 'string') { toast('Refresh the lobby and select a live challenge.'); return; }
      activeGuess = challenge; this.state.guessSelection = null;
      this.showScreen('guess');
      $('guess-opponent').textContent = `${challenge.creator.username} challenged you`;
      $('guess-stake-display').querySelector('span').textContent = this.formatCoins(challenge.stake);
      const stage = $('guess-stage'); stage.classList.add('shuffling');
      stage.querySelectorAll('.hand').forEach(hand => {
        hand.classList.remove('selected','revealed','has-paper','faded','locked','picking'); hand.style.opacity = '';
        hand.onclick = () => this.selectGuess(hand, challenge);
      });
      $('btn-confirm-guess').disabled = true; $('btn-confirm-guess').textContent = 'Pick a Hand';
      $('guess-instruction').textContent = 'Which hand is hiding the paper?';
    };
    Game.submitGuess = async function (challenge) {
      if (this.state.busy || !this.state.guessSelection) return;
      this.state.busy = true; const btn = $('btn-confirm-guess'); btn.disabled = true; btn.textContent = 'Submitting…';
      try {
        const result = await api(`/challenges/${challenge.id}/accept`, { guess: this.state.guessSelection, invite_code: challenge.invite_code || '' }, 'POST');
        this.state.coins = result.balance;
        const c = result.challenge;
        // The accept response confirms settlement. Unlock the solver locally
        // before any background dashboard refresh can complete or fail.
        releaseSettledChallenge(c.id, result.balance);
        activeGuess = null;
        const reveal = { id:c.id, stake:c.stake, commitment:c.commitment, hand:c.result.hand,
          salt:c.result.salt, guess:c.result.guess, winner_id:c.result.winner_id,
          verified:c.result.verified, opponentName:c.creator.username };
        this.state.busy = false; activeGuess = null;
        // Acceptance settles the match immediately on the server. Force a new
        // dashboard read so an older lobby poll cannot keep Create Duel locked.
        await refreshDashboard(true, true);
        this.runReveal(reveal, 'challenger');
      } catch (error) { this.state.busy = false; btn.disabled = false; btn.textContent = 'Confirm choice'; toast(error.message); }
    };
    Game.runReveal = async function (duel, role) {
      if (!duel || !duel.hand) return;
      const uid = window.HANDDUEL_USER?.id;
      const won = duel.winner_id === uid;
      this.showScreen('reveal');
      const stage = $('reveal-stage'); stage.classList.remove('shuffling','shaking');
      const hands = stage.querySelectorAll('.hand');
      hands.forEach(hand => { hand.classList.remove('revealed','has-paper','selected','faded','locked','picking'); hand.style.opacity=''; hand.classList.add('revealed'); if (hand.dataset.side === duel.hand) hand.classList.add('has-paper'); });
      $('result-banner').classList.remove('show'); $('reveal-actions').style.opacity='0'; $('reveal-actions').style.pointerEvents='none';
      $('verification-box').classList.remove('show'); $('reveal-instruction').textContent = duel.verified ? 'Challenge settled · Fair-play check passed' : 'Challenge settled · Verification needs review';
      $('verdict-text').textContent = won ? 'YOU WIN' : 'YOU LOST';
      $('verdict-text').className = `verdict ${won ? 'win' : 'lose'}`;
      $('verdict-sub').textContent = role === 'challenger'
        ? `You chose ${duel.guess}. The paper was in the ${duel.hand} hand.`
        : `${duel.opponentName || 'Your opponent'} chose ${duel.guess}. The paper was in the ${duel.hand} hand.`;
      $('payout-chip').classList.toggle('negative', !won);
      $('payout-amount').textContent = `${won ? '+' : '-'}${this.formatCoins(duel.stake)}`;
      $('result-banner').classList.add('show');
      if (won) { AudioFX.play('win'); spawnParticles(window.innerWidth/2, window.innerHeight*.4); } else AudioFX.play('lose');
      $('reveal-actions').style.opacity = '1'; $('reveal-actions').style.pointerEvents = 'auto';
      $('btn-play-again').onclick = async () => { await refreshDashboard(true, true); this.renderHome(); this.showScreen('home'); };
      // A result can arrive while an older poll is still in flight. Queue a
      // fresh read after it so balances and active-challenge state are current.
      await refreshDashboard(true, true);
    };
  }

  // Account display names are real account usernames, not per-browser demo labels.
  window.saveSettings = async function () {
    const username = $('player-name-input').value.trim().replace(/\s+/g, '_');
    try {
      const result = await api('/profile', { username }, 'PATCH');
      window.HANDDUEL_USER = result.user;
      await refreshDashboard(true);
      $('settings-backdrop').hidden = true;
      toast('Your account username has been updated.');
    } catch (error) { toast(error.message); }
  };

  function setVisibility(value) {
    if (typeof Game === 'undefined') return;
    Game.state.challengeVisibility = value;
    $('visibility-public').classList.toggle('selected', value === 'public');
    $('visibility-private').classList.toggle('selected', value === 'private');
    $('visibility-public').setAttribute('aria-pressed', String(value === 'public'));
    $('visibility-private').setAttribute('aria-pressed', String(value === 'private'));
  }
  $('visibility-public').addEventListener('click', () => setVisibility('public'));
  $('visibility-private').addEventListener('click', () => setVisibility('private'));

  $('daily-claim').addEventListener('click', async () => {
    try { const result = await api('/daily-claim', {}, 'POST'); await refreshDashboard(true); toast(`+${result.amount} virtual coins added to your account.`); }
    catch (error) { toast(error.message); }
  });
  $('reset-link').addEventListener('click', () => {
    if (confirm('Remove old demo-only data stored in this browser? Your HandDuel account, balance and real match history will not be deleted.')) Game.reset();
  });
  const MOTION_KEY = 'handduel_reduce_motion';
  function applyMotionPreference(enabled) {
    document.documentElement.classList.toggle('reduce-motion', enabled);
    const control = $('motion-setting');
    if (control) { control.setAttribute('aria-pressed', String(enabled)); control.textContent = enabled ? 'ON' : 'OFF'; }
  }
  applyMotionPreference(localStorage.getItem(MOTION_KEY) === 'true');
  $('motion-setting').addEventListener('click', () => {
    const enabled = !document.documentElement.classList.contains('reduce-motion');
    localStorage.setItem(MOTION_KEY, String(enabled));
    applyMotionPreference(enabled);
  });
  $('settings-refresh').addEventListener('click', async () => {
    const button = $('settings-refresh'); button.disabled = true; button.textContent = 'Refreshing…';
    try { await refreshDashboard(true); toast('Game data refreshed.'); }
    finally { button.disabled = false; button.textContent = 'Refresh'; }
  });
  $('settings-signout').addEventListener('click', signOut);
  $('resend-verification').addEventListener('click', async () => {
    const button = $('resend-verification'); button.disabled = true; button.textContent = 'Sending…';
    try {
      const result = await api('/auth/resend-verification', { email: window.HANDDUEL_USER?.email || '' }, 'POST');
      toast(result.message);
    } catch (error) { toast(error.message); }
    finally { button.disabled = !!window.HANDDUEL_USER?.email_verified; if (!button.disabled) button.textContent = 'Resend link'; }
  });

  let browseMode = 'lobby';
  let browseOffset = 0;
  let browseTotal = 0;
  let browseBusy = false;
  function browseCard(item, mode) {
    const card = document.createElement('article'); card.className = 'duel-card browse-card';
    if (mode === 'lobby') {
      const name = item.creator?.username || 'Player';
      const affordable = (window.HANDDUEL_USER?.balance || 0) >= item.stake && !(dashboard?.active_challenges || []).length;
      card.innerHTML = `<div class="avatar">${escapeHtml(name.slice(0,1).toUpperCase())}</div><div class="duel-info"><div class="duel-name">${escapeHtml(name)}</div><div class="duel-meta">Open challenge · ${new Date(item.created_at*1000).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'})}</div></div><div class="duel-stake"><div class="coin-dot"></div>${Game.formatCoins(item.stake)}</div><button class="accept-chip" ${affordable ? '' : 'disabled'}>${affordable ? 'Solve' : 'Unavailable'}</button>`;
      if (affordable) card.querySelector('button').addEventListener('click', () => { $('browse-backdrop').hidden = true; Game.startGuess(item); });
    } else {
      const won = item.status === 'settled' && item.won;
      const status = item.status === 'settled' ? (won ? 'Won' : 'Lost') : item.status.charAt(0).toUpperCase()+item.status.slice(1);
      const other = item.opponent_name || 'Opponent';
      card.innerHTML = `<div class="avatar ${won ? 'result-won' : item.status === 'settled' ? 'result-lost' : ''}">${item.status === 'settled' ? (won ? 'W' : 'L') : '—'}</div><div class="duel-info"><div class="duel-name">${status} vs ${escapeHtml(other)}</div><div class="duel-meta">${new Date((item.settled_at || item.created_at)*1000).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'})} · ${item.status}</div></div><div class="duel-stake">${item.status === 'settled' ? (won ? '+' : '-') : ''}${Game.formatCoins(item.stake)}</div>`;
    }
    return card;
  }
  async function loadBrowse(reset = false) {
    if (browseBusy) return;
    if (reset) { browseOffset = 0; browseTotal = 0; $('browse-list').innerHTML = ''; }
    browseBusy = true; $('browse-more').disabled = true; $('browse-tab-lobby').disabled = true; $('browse-tab-history').disabled = true; $('browse-more').textContent = 'Loading…'; $('browse-list').setAttribute('aria-busy','true'); if (reset) $('browse-list').innerHTML = '<div class="empty-state">Loading matches…</div>';
    try {
      const data = await api(`/${browseMode === 'lobby' ? 'lobby' : 'history'}?offset=${browseOffset}&limit=15`);
      browseTotal = data.total;
      data.items.forEach(item => $('browse-list').appendChild(browseCard(item, browseMode)));
      browseOffset += data.items.length;
      $('browse-summary').textContent = browseMode === 'lobby' ? 'Live challenges from other players' : 'Your completed and closed matches';
      $('browse-count').textContent = `${browseOffset} of ${browseTotal}`;
      $('browse-more').hidden = !data.has_more;
      if (!browseOffset) $('browse-list').innerHTML = '<div class="empty-state">Nothing to show here yet.</div>';
    } catch (error) { $('browse-list').innerHTML = ''; $('browse-list').textContent = error.message; }
    finally { browseBusy = false; $('browse-tab-lobby').disabled = false; $('browse-tab-history').disabled = false; $('browse-list').removeAttribute('aria-busy'); $('browse-more').disabled = false; $('browse-more').textContent = 'Load more'; }
  }
  function openBrowse(mode) {
    browseMode = mode; $('browse-backdrop').hidden = false;
    $('browse-tab-lobby').classList.toggle('selected', mode === 'lobby');
    $('browse-tab-history').classList.toggle('selected', mode === 'history');
    $('browse-title').textContent = mode === 'lobby' ? 'Open challenges' : 'Match history';
    loadBrowse(true);
  }
  $('open-view-all').addEventListener('click', () => openBrowse('lobby'));
  $('history-view-all').addEventListener('click', () => openBrowse('history'));
  $('browse-tab-lobby').addEventListener('click', () => { if (browseMode !== 'lobby') { browseMode = 'lobby'; $('browse-tab-lobby').classList.add('selected'); $('browse-tab-history').classList.remove('selected'); $('browse-title').textContent = 'Open challenges'; loadBrowse(true); } });
  $('browse-tab-history').addEventListener('click', () => { if (browseMode !== 'history') { browseMode = 'history'; $('browse-tab-history').classList.add('selected'); $('browse-tab-lobby').classList.remove('selected'); $('browse-title').textContent = 'Match history'; loadBrowse(true); } });
  $('browse-more').addEventListener('click', () => loadBrowse(false));
  $('browse-close').addEventListener('click', () => { $('browse-backdrop').hidden = true; });
  $('browse-backdrop').addEventListener('click', e => { if (e.target.id === 'browse-backdrop') $('browse-backdrop').hidden = true; });

  async function handleAccountLink() {
    const params = new URLSearchParams(location.search);
    const verifyToken = params.get('verify');
    const resetToken = params.get('reset');
    if (verifyToken) {
      try {
        const result = await api('/auth/verify', { token: verifyToken }, 'POST');
        history.replaceState({}, '', location.pathname);
        if (token) { await refreshDashboard(true); toast(result.message); }
        else { showGate(); setAuthMode('login'); setMessage('auth-message', result.message); }
      } catch (error) {
        history.replaceState({}, '', location.pathname);
        showGate(); setAuthMode('login'); setMessage('auth-message', error.message, true);
      }
      return true;
    }
    if (resetToken) {
      showGate(); setAuthMode('login');
      $('auth-form').hidden = true; $('auth-extra-actions').hidden = true;
      $('reset-form').hidden = false;
      $('auth-heading').textContent = 'Choose a new password';
      setMessage('auth-message', 'Enter a new password for your HandDuel account.');
      return true;
    }
    return false;
  }

  async function boot() {
    if (!token) { showGate(); setAuthMode('register'); return; }
    let lastError = null;
    const retryDelays = [1500, 3000, 5000];
    for (let attempt = 0; attempt < 4; attempt++) {
      try {
        // One authenticated dashboard request replaces the old /me + /dashboard
        // sequence, so returning users make one round trip before seeing real data.
        const data = await api('/dashboard', null, 'GET');
        applyDashboard(data, true);
        showGame();
        startPolling();
        return;
      } catch (error) {
        // A 401 already clears the token in forceSignIn. Keep valid sessions
        // when a free instance or database is merely waking from idle.
        if (!token) return;
        lastError = error;
        if (attempt < retryDelays.length) {
          await new Promise(resolve => setTimeout(resolve, retryDelays[attempt]));
        }
      }
    }
    showGate();
    setAuthMode('login');
    setMessage('auth-message',
      'HandDuel is taking longer than usual to wake up. Your session is saved; please refresh in a moment.',
      true);
    console.warn('HandDuel startup could not reach the server:', lastError);
  }
  // Own the Post Challenge click at the document capture phase. This prevents
  // any older prototype/bubble handler or parent navigation handler from
  // swallowing the authenticated submission after a match has settled.
  document.addEventListener('click', event => {
    const button = event.target && event.target.closest
      ? event.target.closest('#btn-post') : null;
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    if (typeof Game !== 'undefined' && typeof Game.postChallenge === 'function') {
      Promise.resolve(Game.postChallenge()).catch(error => {
        console.error('Post Challenge click failed:', error);
        toast(error?.message || 'Could not post challenge. Please try again.');
        postingChallenge = false;
        Game.state.busy = false;
        button.disabled = false;
        Game.updatePostButton();
      });
    }
  }, true);

  handleAccountLink().then(handled => { if (!handled) boot(); });
})();
